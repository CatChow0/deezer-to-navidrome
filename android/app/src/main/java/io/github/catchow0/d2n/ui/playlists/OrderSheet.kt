package io.github.catchow0.d2n.ui.playlists

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.drawText
import androidx.compose.runtime.saveable.rememberSaveable
import io.github.catchow0.d2n.data.OrderAnswer
import io.github.catchow0.d2n.data.OrderSeam
import io.github.catchow0.d2n.data.OrderSuggestion
import io.github.catchow0.d2n.data.OrderTrack
import io.github.catchow0.d2n.data.SuggestionsAnswer
import io.github.catchow0.d2n.ui.common.Remote
import io.github.catchow0.d2n.ui.components.ButtonKind
import io.github.catchow0.d2n.ui.components.ConfirmDialog
import io.github.catchow0.d2n.ui.components.D2nButton
import io.github.catchow0.d2n.ui.components.EmptyState
import io.github.catchow0.d2n.ui.components.Skeleton
import io.github.catchow0.d2n.ui.components.ToggleRow
import io.github.catchow0.d2n.ui.components.plural
import io.github.catchow0.d2n.ui.theme.D2nColors
import io.github.catchow0.d2n.ui.theme.D2nShapes

private val STATE = mapOf(
    "deezer" to "Deezer's order",
    "navidrome" to "Navidrome's order",
    "draft" to "Draft, not published yet",
    "published" to "Custom order, published in Navidrome",
)

private fun summaryLine(order: OrderAnswer): String {
    val original = order.summary.original
    val current = order.summary.current
    val name = STATE[order.source].orEmpty()
    val jumps = if (order.state == order.source) "${plural(original.rough, "jump")} between tracks in $name."
    else "${plural(original.rough, "jump")} in $name, ${current.rough} in this one."
    val unknown = if (current.unknown > 0) " ${plural(current.unknown, "transition")} cannot be judged yet: tempo or genre not known." else ""
    val curve = order.summary.curveFit?.let { " Follows your curve: ${if (it < 0.12) "closely" else if (it < 0.2) "fairly" else "loosely"}." }.orEmpty()
    return jumps + unknown + curve
}

private val PRESET_LABELS = mapOf("smooth" to "Smooth only", "build" to "Build up", "peak" to "Peak", "wind_down" to "Wind down")
private val HANDLE_AT = listOf("start", "first quarter", "middle", "third quarter", "end")

// The web drawer's colours: validated together on this dark surface (dataviz validator).
private val ChartActual = Color(0xFF0EA5C6)
private val ChartTarget = Color(0xFFE0479E)

private enum class Confirm { Replace, Reset }

private fun resetLabel(order: OrderAnswer?) = if (order?.source == "navidrome") "Back to the original order" else "Back to Deezer's order"

/** Reorder: the web drawer's order, with arrows instead of drag and drop. */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
internal fun OrderSheet(
    order: Remote<OrderAnswer>,
    busy: Boolean,
    online: Boolean,
    onPropose: (replace: Boolean) -> Unit,
    onMove: (from: Int, to: Int) -> Unit,
    onPublish: () -> Unit,
    onDiscard: () -> Unit,
    onReset: () -> Unit,
    onDismiss: () -> Unit,
    suggestions: SuggestionsAnswer = SuggestionsAnswer(),
    onCurve: (preset: String, points: List<Double>?) -> Unit = { _, _ -> },
    onGenre: (enabled: Boolean) -> Unit = {},
    onFill: (after: String, key: String) -> Unit = { _, _ -> },
    onFillAll: () -> Unit = {},
    onRemove: (key: String) -> Unit = {},
    analysing: Boolean = false,
    onAnalyse: () -> Unit = {},
) {
    var confirm by remember { mutableStateOf<Confirm?>(null) }
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = D2nColors.Ink2,
        contentColor = D2nColors.Text,
    ) {
        Column(Modifier.fillMaxWidth().fillMaxHeight(0.92f).navigationBarsPadding().padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text("Reorder", Modifier.semantics { heading() }, style = MaterialTheme.typography.titleMedium)
            val shown = order.value
            when {
                shown == null && order.error != null -> EmptyState(order.error)
                shown == null -> Skeleton(Modifier.fillMaxWidth().height(56.dp))
                else -> {
                    Text(
                        STATE[shown.state].orEmpty(),
                        style = MaterialTheme.typography.labelLarge,
                        color = when (shown.state) {
                            "draft" -> D2nColors.Partial
                            "published" -> D2nColors.Info
                            else -> D2nColors.Text
                        },
                    )
                    Text(summaryLine(shown), style = MaterialTheme.typography.bodySmall, color = D2nColors.Muted)
                    val enabled = online && !busy && !shown.proposing
                    if (!shown.canEdit) {
                        Text("This playlist belongs to another account: its owner chooses its order.", style = MaterialTheme.typography.bodySmall, color = D2nColors.Muted)
                    } else {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            when {
                                shown.proposing -> D2nButton("Proposing an order…", {}, enabled = false)
                                shown.state == shown.source -> D2nButton("Propose a smoother order", { onPropose(false) }, enabled = enabled)
                                shown.state == "draft" -> {
                                    D2nButton("Publish to Navidrome", onPublish, enabled = enabled)
                                    if (suggestions.suggestions.isNotEmpty()) {
                                        D2nButton(fillAllLabel(suggestions.suggestions.size), onFillAll, kind = ButtonKind.Ghost, enabled = enabled)
                                    }
                                    D2nButton("Discard draft", onDiscard, kind = ButtonKind.Ghost, enabled = enabled)
                                    D2nButton("Propose again", { confirm = Confirm.Replace }, kind = ButtonKind.Ghost, enabled = enabled)
                                }
                                else -> {
                                    if (suggestions.suggestions.isNotEmpty()) {
                                        D2nButton(fillAllLabel(suggestions.suggestions.size), onFillAll, kind = ButtonKind.Ghost, enabled = enabled)
                                    }
                                    D2nButton("Propose again", { onPropose(false) }, kind = ButtonKind.Ghost, enabled = enabled)
                                }
                            }
                            if (shown.canReset && !shown.proposing) {
                                D2nButton(resetLabel(shown), { confirm = Confirm.Reset }, kind = ButtonKind.Ghost, enabled = enabled)
                            }
                        }
                    }
                    val sound = suggestions.sound
                    // The status is the last batch's: right after a restart nothing is known, so the button stays.
                    if (shown.canEdit && (sound.total == 0 || sound.analyzed < sound.total || sound.running)) {
                        val count = if (sound.total > 0) "${sound.analyzed} of ${sound.total} files" else ""
                        Text(
                            when {
                                sound.running -> "Listening to your library for Fill in" + if (count.isNotEmpty()) ": $count" else "…"
                                count.isNotEmpty() -> "Listening to your library for Fill in: $count. It goes on a little at a time."
                                else -> "Fill in uses the sound of your library, listened to a little at a time."
                            },
                            style = MaterialTheme.typography.bodySmall, color = D2nColors.Faint,
                        )
                        if (sound.taskId == null) {
                            D2nButton("Analyse now", onAnalyse, kind = ButtonKind.Ghost, small = true, enabled = online && !analysing)
                        }
                    }
                    if (shown.tracks.isEmpty()) EmptyState("This playlist has no tracks yet.")
                    val seams = shown.seams.associateBy { it.after }
                    val fills = if (shown.seams.isEmpty()) emptyMap() else suggestions.suggestions.associateBy { it.after }
                    LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(0.dp)) {
                        if (shown.tracks.size > 1) {
                            if (shown.canEdit) item(key = "genre") {
                                ToggleRow("Take genre into account", shown.genre, onGenre, enabled = enabled,
                                    description = "Off: only tempo, intensity and sound make the order. Propose again to apply it.")
                            }
                            item(key = "chart") { IntensityChart(shown, shown.canEdit && enabled, onCurve) }
                        }
                        itemsIndexed(shown.tracks, key = { _, track -> track.key }) { index, track ->
                            Column {
                                OrderLine(track, index, shown.tracks.size, shown.canEdit && enabled, onMove, onRemove)
                                if (index < shown.tracks.lastIndex) {
                                    SeamLine(seams[track.key], fills[track.key]?.takeIf { shown.canEdit }, enabled, onFill)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    when (confirm) {
        Confirm.Replace -> ConfirmDialog(
            title = "Replace your draft?",
            text = "A new proposal replaces the order you are editing.",
            confirmLabel = "Replace",
            onConfirm = {
                confirm = null
                onPropose(true)
            },
            onDismiss = { confirm = null },
        )
        Confirm.Reset -> ConfirmDialog(
            title = "${resetLabel(order.value)}?",
            text = "Navidrome plays this playlist as it was before Reorder. Your draft and the tracks filled in from your library leave it.",
            confirmLabel = resetLabel(order.value),
            onConfirm = {
                confirm = null
                onReset()
            },
            onDismiss = { confirm = null },
        )
        null -> {}
    }
}

private fun fillAllLabel(count: Int) = if (count == 1) "Fill the jump from your library" else "Fill all $count jumps from your library"

/** This order's intensity, track by track (start to end), and the curve wanted along it, whose 5 points move. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun IntensityChart(order: OrderAnswer, editable: Boolean, onCurve: (String, List<Double>?) -> Unit) {
    val points = order.curve?.points?.takeIf { it.size == 5 }
    val preset = order.curve?.preset ?: "smooth"
    Column(Modifier.fillMaxWidth().padding(bottom = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (editable) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                CURVE_PRESETS.forEach { (name, values) ->
                    val chosen = if (points == null) name == "smooth" else name == preset
                    D2nButton(PRESET_LABELS.getValue(name), { onCurve(name, values) },
                        Modifier.semantics { selected = chosen }, kind = if (chosen) ButtonKind.Primary else ButtonKind.Ghost, small = true)
                }
            }
            Text(if (points != null) "Drag the points to draw your own, then Propose again: the order below does not change until you do." else "Pick a curve to shape the intensity along the playlist.",
                style = MaterialTheme.typography.bodySmall, color = D2nColors.Muted)
        }
        val scale = order.scale
        var zoomed by rememberSaveable { mutableStateOf(true) }
        val full = !zoomed || scale == null
        // A curve point (0..1 of the playlist's band) on the chart, and back.
        fun plotted(v: Double) = if (full && scale != null) (scale.low + v * (scale.high - scale.low)) / 100 else v
        fun fromPlot(v: Double) = if (full && scale != null) (v * 100 - scale.low) / (scale.high - scale.low).coerceAtLeast(1.0) else v
        FlowRow(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            LegendKey(ChartActual, dashed = false, "Intensity of each track, in order")
            if (points != null) LegendKey(ChartTarget, dashed = true, "Wanted curve")
        }
        if (scale != null) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                D2nButton("Zoomed on this playlist", { zoomed = true }, Modifier.semantics { selected = zoomed },
                    kind = if (zoomed) ButtonKind.Primary else ButtonKind.Ghost, small = true)
                D2nButton("Full 0–100", { zoomed = false }, Modifier.semantics { selected = !zoomed },
                    kind = if (zoomed) ButtonKind.Ghost else ButtonKind.Primary, small = true)
            }
            Text("This playlist: ${scale.low.roundToInt()}–${scale.high.roundToInt()} of 100. A jump between two tracks is ${scale.jump}+ points.",
                style = MaterialTheme.typography.bodySmall, color = D2nColors.Muted)
        }
        var dragged by remember { mutableStateOf<Int?>(null) }
        val current by rememberUpdatedState(points)
        val convert by rememberUpdatedState(::fromPlot)
        val tracks = order.tracks
        val measurer = rememberTextMeasurer()
        val tickStyle = MaterialTheme.typography.labelSmall.copy(color = D2nColors.Muted)
        // Real values on the axis either way: 0 to 100, or the band the zoomed view spans.
        val ticks = if (full) listOf(0, 25, 50, 75, 100).map { it / 100.0 to "$it" }
        else listOf(0.0, 0.5, 1.0).map { it to "${(scale.low + it * (scale.high - scale.low)).roundToInt()}" }
        // How tall a jump is here: the same points look much taller when zoomed on a narrow band.
        val jumpTall = scale?.let { (if (full) it.jump / 100.0 else it.jump / (it.high - it.low).coerceAtLeast(1.0)).coerceAtMost(1.0) }
        Canvas(
            Modifier.fillMaxWidth().height(130.dp)
                .semantics {
                    contentDescription = "Intensity along the playlist" +
                        (if (full) ", on the full 0 to 100 scale" else ", zoomed on ${scale.low.roundToInt()} to ${scale.high.roundToInt()} of 100") +
                        if (points != null) ", and the wanted curve" else ""
                }
                .pointerInput(editable, full) {
                    if (!editable) return@pointerInput
                    val pad = 10.dp.toPx()
                    val left = pad + 28.dp.toPx()
                    val right = size.width - pad - 40.dp.toPx()
                    fun value(y: Float) = (1 - (y - pad) / (size.height - 2 * pad)).coerceIn(0f, 1f).toDouble()
                    detectDragGestures(
                        onDragStart = { start ->
                            val shown = current ?: return@detectDragGestures
                            val xs = (0..4).map { left + it * (right - left) / 4 }
                            dragged = xs.indices.minByOrNull { kotlin.math.abs(xs[it] - start.x) }
                                ?.takeIf { kotlin.math.abs(xs[it] - start.x) < 48.dp.toPx() && shown.isNotEmpty() }
                        },
                        onDragEnd = { dragged = null },
                        onDragCancel = { dragged = null },
                    ) { change, _ ->
                        val index = dragged ?: return@detectDragGestures
                        val shown = current ?: return@detectDragGestures
                        change.consume()
                        val wanted = convert(value(change.position.y)).coerceIn(0.0, 1.0)
                        onCurve("custom", shown.toMutableList().also { it[index] = Math.round(wanted * 100) / 100.0 })
                    }
                },
        ) {
            val pad = 10.dp.toPx()
            val left = pad + 28.dp.toPx()
            val right = size.width - pad - 40.dp.toPx()
            fun y(v: Double) = pad + (1 - v.coerceIn(0.0, 1.0).toFloat()) * (size.height - 2 * pad)
            ticks.forEach { (at, label) ->
                drawLine(D2nColors.Line, Offset(left, y(at)), Offset(right, y(at)), 1.dp.toPx())
                val text = measurer.measure(label, tickStyle)
                drawText(text, topLeft = Offset(left - 6.dp.toPx() - text.size.width, y(at) - text.size.height / 2))
            }
            if (jumpTall != null) {
                val x = right + 10.dp.toPx()
                val tick = 4.dp.toPx()
                val stroke = 1.5.dp.toPx()
                drawLine(D2nColors.TextSoft, Offset(x, y(0.0)), Offset(x, y(jumpTall)), stroke)
                drawLine(D2nColors.TextSoft, Offset(x - tick, y(jumpTall)), Offset(x + tick, y(jumpTall)), stroke)
                drawLine(D2nColors.TextSoft, Offset(x - tick, y(0.0)), Offset(x + tick, y(0.0)), stroke)
                val text = measurer.measure("jump", tickStyle)
                drawText(text, topLeft = Offset(x + 6.dp.toPx(), (y(0.0) + y(jumpTall)) / 2 - text.size.height / 2))
            }
            fun at(track: OrderTrack) = if (full) track.intensity?.let { it / 100.0 } else track.level
            // The first track sits under the curve's first point, the last under its last.
            val step = (right - left) / (tracks.size - 1).coerceAtLeast(1)
            tracks.forEachIndexed { i, track ->
                val here = Offset(left + i * step, y(at(track) ?: return@forEachIndexed))
                val before = tracks.getOrNull(i - 1)?.let(::at)?.let { Offset(left + (i - 1) * step, y(it)) }
                drawLine(ChartActual, before ?: here, here, 2.dp.toPx(), StrokeCap.Round)
            }
            if (points != null) {
                val xs = (0..4).map { left + it * (right - left) / 4 }
                val dash = PathEffect.dashPathEffect(floatArrayOf(6.dp.toPx(), 4.dp.toPx()))
                for (k in 0 until 4) {
                    drawLine(ChartTarget, Offset(xs[k], y(plotted(points[k]))), Offset(xs[k + 1], y(plotted(points[k + 1]))), 2.dp.toPx(), pathEffect = dash)
                }
                if (editable) points.forEachIndexed { k, v -> drawCircle(ChartTarget, 7.dp.toPx(), Offset(xs[k], y(plotted(v)))) }
            }
        }
        if (editable && points != null) {
            // The same points, one step at a time, for a screen reader or a switch.
            FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                points.forEachIndexed { k, v ->
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        val real = scale?.let { " (now ${(it.low + v * (it.high - it.low)).roundToInt()} of 100)" }.orEmpty()
                        D2nButton("−", { onCurve("custom", points.toMutableList().also { it[k] = (v - 0.05).coerceAtLeast(0.0) }) },
                            Modifier.semantics { contentDescription = "Less intense at the ${HANDLE_AT[k]}$real" }, kind = ButtonKind.Ghost, small = true)
                        D2nButton("+", { onCurve("custom", points.toMutableList().also { it[k] = (v + 0.05).coerceAtMost(1.0) }) },
                            Modifier.semantics { contentDescription = "More intense at the ${HANDLE_AT[k]}$real" }, kind = ButtonKind.Ghost, small = true)
                    }
                }
            }
        }
    }
}

@Composable
private fun LegendKey(color: Color, dashed: Boolean, label: String) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Canvas(Modifier.width(18.dp).height(2.dp)) {
            drawLine(color, Offset(0f, size.height / 2), Offset(size.width, size.height / 2), 2.dp.toPx(),
                pathEffect = if (dashed) PathEffect.dashPathEffect(floatArrayOf(4.dp.toPx(), 3.dp.toPx())) else null)
        }
        Text(label, style = MaterialTheme.typography.labelSmall, color = D2nColors.TextSoft)
    }
}

@Composable
private fun OrderLine(track: OrderTrack, index: Int, count: Int, editable: Boolean, onMove: (Int, Int) -> Unit, onRemove: (String) -> Unit) {
    val name = track.title.ifBlank { track.name }
    Row(
        Modifier.fillMaxWidth().background(D2nColors.GlassRaised, D2nShapes.Tile).padding(horizontal = 12.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text("${index + 1}", Modifier.width(26.dp), style = MaterialTheme.typography.labelMedium, color = D2nColors.Faint)
        Column(Modifier.weight(1f)) {
            Text(name, style = MaterialTheme.typography.bodyMedium, maxLines = 1)
            val details = listOfNotNull(
                if (track.added) "From your library" else null,
                track.artist.ifBlank { null }, track.bpm?.let { "${it.toInt()} BPM" }, track.genre,
            ).joinToString(" · ")
            Text(details, style = MaterialTheme.typography.bodySmall, color = if (track.added) D2nColors.Info else D2nColors.Muted, maxLines = 1)
        }
        if (track.energyIn != null && track.energyOut != null) {
            Canvas(Modifier.width(28.dp).height(14.dp).semantics {
                contentDescription = "Intensity ${(track.energyIn * 100).toInt()} at the start, ${(track.energyOut * 100).toInt()} at the end"
            }) {
                drawLine(ChartActual, Offset(0f, (1 - track.energyIn.toFloat()) * size.height), Offset(size.width, (1 - track.energyOut.toFloat()) * size.height),
                    2.dp.toPx(), StrokeCap.Round)
            }
        }
        if (editable && track.added) {
            D2nButton("✕", { onRemove(track.key) }, Modifier.semantics { contentDescription = "Take $name out of the order" }, kind = ButtonKind.Ghost, small = true)
        }
        if (editable) {
            D2nButton("↑", { onMove(index, index - 1) }, Modifier.semantics { contentDescription = "Move $name up" }, kind = ButtonKind.Ghost, small = true, enabled = index > 0)
            D2nButton("↓", { onMove(index, index + 1) }, Modifier.semantics { contentDescription = "Move $name down" }, kind = ButtonKind.Ghost, small = true, enabled = index < count - 1)
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SeamLine(seam: OrderSeam?, fill: OrderSuggestion?, enabled: Boolean, onFill: (String, String) -> Unit) {
    // No seam: a move not saved yet, judged again once it is.
    val (label, color) = when (seam?.label) {
        "smooth" -> "Smooth" to D2nColors.Ok
        "ok" -> "Fine" to D2nColors.Muted
        "rough" -> "Jump" to D2nColors.Miss
        "unknown" -> "Not known" to D2nColors.Faint
        else -> "" to D2nColors.Faint
    }
    FlowRow(Modifier.padding(start = 48.dp, top = 2.dp, bottom = 2.dp), verticalArrangement = Arrangement.Center, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Box(Modifier.align(Alignment.CenterVertically).width(22.dp).height(2.dp).background(color))
        Text(label, Modifier.align(Alignment.CenterVertically), style = MaterialTheme.typography.labelSmall, color = color)
        if (fill != null) {
            D2nButton("+ Fill with ${fill.name}", { onFill(fill.after, fill.key) }, kind = ButtonKind.Ghost, small = true, enabled = enabled)
        }
    }
}
