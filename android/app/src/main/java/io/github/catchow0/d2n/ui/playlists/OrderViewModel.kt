package io.github.catchow0.d2n.ui.playlists

import androidx.lifecycle.viewModelScope
import io.github.catchow0.d2n.data.ApiFailure
import io.github.catchow0.d2n.data.CurveRequest
import io.github.catchow0.d2n.data.D2nApi
import io.github.catchow0.d2n.data.FillRequest
import io.github.catchow0.d2n.data.GenreRequest
import io.github.catchow0.d2n.data.OrderAnswer
import io.github.catchow0.d2n.data.OrderCurve
import io.github.catchow0.d2n.data.SuggestionsAnswer
import io.github.catchow0.d2n.data.TaskStarted
import io.github.catchow0.d2n.ui.common.D2nViewModel
import io.github.catchow0.d2n.ui.common.Notice
import io.github.catchow0.d2n.ui.common.Remote
import io.github.catchow0.d2n.ui.common.ScreenDeps
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** The curves offered next to Propose; Smooth only is no curve. */
val CURVE_PRESETS: List<Pair<String, List<Double>?>> = listOf(
    "smooth" to null,
    "build" to listOf(0.2, 0.35, 0.5, 0.7, 0.9),
    "peak" to listOf(0.3, 0.5, 0.75, 0.9, 0.45),
    "wind_down" to listOf(0.85, 0.7, 0.5, 0.35, 0.2),
)

/** The list with the item at [from] moved to [to]; out of range leaves it as it was. */
fun <T> List<T>.moved(from: Int, to: Int): List<T> {
    if (from !in indices || to !in indices || from == to) return this
    return toMutableList().apply { add(to, removeAt(from)) }
}

/**
 * Reorder, for a Deezer playlist or one made in Navidrome: a draft edited here and
 * published by nothing but publishOrder. A screen gives the calls of its own URLs.
 */
abstract class OrderViewModel(deps: ScreenDeps) : D2nViewModel(deps) {
    private companion object {
        const val DRAFT_SAVE_DELAY_MILLIS = 400L
        const val PROPOSAL_POLL_MILLIS = 2_000L
    }

    protected val _order = MutableStateFlow(Remote<OrderAnswer>())
    val order: StateFlow<Remote<OrderAnswer>> = _order

    private val _suggestions = MutableStateFlow(SuggestionsAnswer())

    /** Tracks of the library that bridge the jumps left, for the order on screen. */
    val suggestions: StateFlow<SuggestionsAnswer> = _suggestions

    private var savingDraft: Job? = null
    private var savingCurve: Job? = null

    protected abstract suspend fun D2nApi.readOrder(): OrderAnswer

    protected abstract suspend fun D2nApi.saveDraft(keys: List<String>): OrderAnswer

    protected abstract suspend fun D2nApi.startProposal(replace: Boolean): TaskStarted

    protected abstract suspend fun D2nApi.saveCurve(body: CurveRequest): OrderAnswer

    protected abstract suspend fun D2nApi.saveGenre(body: GenreRequest): OrderAnswer

    protected abstract suspend fun D2nApi.readSuggestions(): SuggestionsAnswer

    protected abstract suspend fun D2nApi.fillIn(body: FillRequest): OrderAnswer

    fun loadOrder() {
        viewModelScope.launch {
            _order.fill { readOrder() }
            loadSuggestions()
        }
    }

    private suspend fun loadSuggestions() {
        val shown = _order.value.value ?: return
        if (!shown.canEdit || shown.proposing) return
        try {
            _suggestions.value = call { readSuggestions() }
        } catch (_: ApiFailure) {
            // Suggestions are a bonus: the order still works without them.
        }
    }

    /** A task: the server listens to the files, then the draft is read again until it is in. */
    fun proposeOrder(replace: Boolean) {
        act(
            "order",
            { startProposal(replace) },
            done = { Notice("Proposing a smoother order…", it.taskId) },
            after = {
                _order.update { remote -> remote.copy(value = remote.value?.copy(proposing = true)) }
                while (_order.value.value?.proposing == true) {
                    delay(PROPOSAL_POLL_MILLIS)
                    _order.fill { readOrder() }
                    if (_order.value.error != null) break
                }
                loadSuggestions()
            },
        )
    }

    /** The wanted intensity at once on screen, saved once the finger pauses. */
    fun setCurve(preset: String, points: List<Double>?) {
        val shown = _order.value.value ?: return
        _order.value = _order.value.copy(value = shown.copy(curve = points?.let { OrderCurve(preset, it) }))
        savingCurve?.cancel()
        savingCurve = viewModelScope.launch {
            delay(DRAFT_SAVE_DELAY_MILLIS)
            try {
                val saved = call { saveCurve(CurveRequest(preset, points)) }
                // Only the summary: the tracks on screen may hold moves not saved yet.
                _order.update { it.copy(value = it.value?.copy(summary = saved.summary)) }
            } catch (e: ApiFailure) {
                notify(e.message ?: "The curve was not saved.")
            }
        }
    }

    /** The server never starts a second analysis: a click joins the one running. */
    fun analyseSound() {
        act(
            "sound",
            { analyseLibrarySound() },
            done = { Notice("Listening to your library…", it.taskId) },
            after = { started -> _suggestions.update { it.copy(sound = it.sound.copy(running = true, taskId = started.taskId)) } },
        )
    }

    fun setGenre(enabled: Boolean) = orderAction(if (enabled) "Genre counts again: propose to use it" else "Genre no longer counts: propose to use it") {
        saveGenre(GenreRequest(enabled))
    }

    fun fill(after: String, key: String) = orderAction("Filled in: publish to hear it") { fillIn(FillRequest(after = after, key = key)) }

    fun fillAll() = orderAction("Filled in from your library: publish to hear it") { fillIn(FillRequest(all = true)) }

    /** A track filled in from the library leaves the draft. */
    fun removeTrack(key: String) {
        val shown = _order.value.value ?: return
        _order.value = _order.value.copy(value = shown.copy(tracks = shown.tracks.filter { it.key != key }, state = "draft", seams = emptyList()))
        _suggestions.value = SuggestionsAnswer()
        savingDraft?.cancel()
        savingDraft = viewModelScope.launch {
            delay(DRAFT_SAVE_DELAY_MILLIS)
            saveDraftNow()
        }
    }

    /** Moves at once on screen; the whole draft is saved once the moves pause. */
    fun moveTrack(from: Int, to: Int) {
        val shown = _order.value.value ?: return
        val tracks = shown.tracks.moved(from, to)
        if (tracks === shown.tracks) return
        // The seams are judged again by the server once the draft is saved.
        _order.value = _order.value.copy(value = shown.copy(tracks = tracks, state = "draft", seams = emptyList()))
        _suggestions.value = SuggestionsAnswer()
        savingDraft?.cancel()
        savingDraft = viewModelScope.launch {
            delay(DRAFT_SAVE_DELAY_MILLIS)
            saveDraftNow()
        }
    }

    private suspend fun saveDraftNow() {
        val keys = _order.value.value?.tracks?.map { it.key } ?: return
        try {
            _order.value = Remote(call { saveDraft(keys) }, loading = false)
            loadSuggestions()
        } catch (e: ApiFailure) {
            notify(e.message ?: "The order was not saved.")
            loadOrder()
        }
    }

    /** A draft still waiting to be saved is saved first. */
    private suspend fun flushDraft() {
        if (savingDraft?.isActive == true) {
            savingDraft?.cancel()
            saveDraftNow()
        }
    }

    /** An action whose answer is the new order; a failure reads the order again. */
    protected fun orderAction(message: String, block: suspend D2nApi.() -> OrderAnswer) {
        viewModelScope.launch {
            flushDraft()
            var answered = false
            act("order", block, done = { Notice(message) }, after = {
                _order.value = Remote(it, loading = false)
                answered = true
            })?.join() ?: return@launch
            loadSuggestions()
            // Refused (a playlist changed meanwhile has its draft fitted to it): show what the server keeps.
            if (!answered) loadOrder()
        }
    }
}
