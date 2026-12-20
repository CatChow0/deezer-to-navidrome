package io.github.catchow0.d2n.ui.playlists

import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import io.github.catchow0.d2n.R
import io.github.catchow0.d2n.data.CurveRequest
import io.github.catchow0.d2n.data.D2nApi
import io.github.catchow0.d2n.data.DraftRequest
import io.github.catchow0.d2n.data.FillRequest
import io.github.catchow0.d2n.data.GenreRequest
import io.github.catchow0.d2n.data.NavidromePlaylist
import io.github.catchow0.d2n.data.ProposeRequest
import io.github.catchow0.d2n.ui.common.Remote
import io.github.catchow0.d2n.ui.common.ScreenDeps
import io.github.catchow0.d2n.ui.components.Banner
import io.github.catchow0.d2n.ui.components.BannerTone
import io.github.catchow0.d2n.ui.components.EmptyState
import io.github.catchow0.d2n.ui.components.IconAction
import io.github.catchow0.d2n.ui.components.LocalOnline
import io.github.catchow0.d2n.ui.components.ListRow
import io.github.catchow0.d2n.ui.components.ScreenScaffold
import io.github.catchow0.d2n.ui.components.formatDuration
import io.github.catchow0.d2n.ui.components.plural
import io.github.catchow0.d2n.ui.components.remote
import io.github.catchow0.d2n.ui.theme.D2nColors
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

/** A playlist the user made in Navidrome, read from Navidrome as that user; Reorder is
 *  the one change the app makes to it, when the user publishes it. */
class NavidromePlaylistViewModel(deps: ScreenDeps, private val account: String, private val id: String) : OrderViewModel(deps) {
    private val _playlist = MutableStateFlow(Remote<NavidromePlaylist>())
    val playlist: StateFlow<Remote<NavidromePlaylist>> = _playlist

    init {
        refresh()
    }

    fun refresh() {
        viewModelScope.launch { _playlist.fill { navidromePlaylist(account, id).playlist } }
    }

    override suspend fun D2nApi.readOrder() = navidromeOrder(account, id)

    override suspend fun D2nApi.saveDraft(keys: List<String>) = saveNavidromeOrderDraft(account, id, DraftRequest(keys))

    override suspend fun D2nApi.startProposal(replace: Boolean) = proposeNavidromeOrder(account, id, ProposeRequest(replace))

    override suspend fun D2nApi.saveCurve(body: CurveRequest) = saveNavidromeOrderCurve(account, id, body)

    override suspend fun D2nApi.saveGenre(body: GenreRequest) = saveNavidromeOrderGenre(account, id, body)

    override suspend fun D2nApi.readSuggestions() = navidromeOrderSuggestions(account, id)

    override suspend fun D2nApi.fillIn(body: FillRequest) = fillNavidromeOrder(account, id, body)

    fun publishOrder() = orderAction("Published: Navidrome plays this order") {
        publishNavidromeOrder(account, id).also { refresh() }
    }

    fun resetOrder() = orderAction("Navidrome plays the original order again") {
        resetNavidromeOrder(account, id).also { refresh() }
    }

    fun discardOrder() = orderAction("Draft discarded") { discardNavidromeOrder(account, id) }
}

@Composable
fun NavidromePlaylistScreen(vm: NavidromePlaylistViewModel, name: String, onBack: () -> Unit) {
    val playlist by vm.playlist.collectAsStateWithLifecycle()
    val busy by vm.busy.collectAsStateWithLifecycle()
    val online = LocalOnline.current
    var reordering by rememberSaveable { mutableStateOf(false) }
    ScreenScaffold(
        title = playlist.value?.name?.ifBlank { null } ?: name,
        onBack = onBack,
        actions = {
            IconAction(R.drawable.ic_sort, "Reorder", {
                vm.loadOrder()
                reordering = true
            }, enabled = online)
        },
        refreshing = playlist.refreshing,
        onRefresh = vm::refresh,
    ) {
        item(key = "note") { Banner("Made by hand in Navidrome: change it there, or reorder it here.", BannerTone.Info) }
        remote(playlist, onRetry = vm::refresh, skeletons = 6, skeletonHeight = 56.dp) { found ->
            item(key = "count") {
                Text(
                    listOf(plural(found.songCount, "track"), formatDuration(found.duration)).filter(String::isNotBlank).joinToString(" · "),
                    style = MaterialTheme.typography.bodySmall,
                    color = D2nColors.Muted,
                )
            }
            if (found.tracks.isEmpty()) item(key = "empty") { EmptyState("This playlist is empty.") }
            itemsIndexed(found.tracks) { index, track ->
                ListRow(
                    title = track.title,
                    subtitle = listOf(track.artist, track.album, formatDuration(track.duration)).filter(String::isNotBlank).joinToString(" · "),
                    leading = { Text("${index + 1}", Modifier.width(28.dp), style = MaterialTheme.typography.labelMedium, color = D2nColors.Faint) },
                )
            }
        }
    }
    if (reordering) {
        val order by vm.order.collectAsStateWithLifecycle()
        OrderSheet(
            order = order,
            busy = "order" in busy,
            online = online,
            onPropose = vm::proposeOrder,
            onMove = vm::moveTrack,
            onPublish = vm::publishOrder,
            onDiscard = vm::discardOrder,
            onReset = vm::resetOrder,
            onDismiss = { reordering = false },
            suggestions = vm.suggestions.collectAsStateWithLifecycle().value,
            onCurve = vm::setCurve,
            onGenre = vm::setGenre,
            onFill = vm::fill,
            onFillAll = vm::fillAll,
            onRemove = vm::removeTrack,
            analysing = "sound" in busy,
            onAnalyse = vm::analyseSound,
        )
    }
}
