package io.github.catchow0.d2n.testutil

import io.github.catchow0.d2n.data.AppInfo
import io.github.catchow0.d2n.data.AuthStatus
import io.github.catchow0.d2n.data.CancelAnswer
import io.github.catchow0.d2n.data.CurveRequest
import io.github.catchow0.d2n.data.FillRequest
import io.github.catchow0.d2n.data.GenreRequest
import io.github.catchow0.d2n.data.SuggestionsAnswer
import io.github.catchow0.d2n.data.DraftRequest
import io.github.catchow0.d2n.data.OrderAnswer
import io.github.catchow0.d2n.data.ProposeRequest
import io.github.catchow0.d2n.data.Credentials
import io.github.catchow0.d2n.data.D2nApi
import io.github.catchow0.d2n.data.ServerInfo
import io.github.catchow0.d2n.data.SignedIn
import io.github.catchow0.d2n.data.SignedOut
import io.github.catchow0.d2n.data.TaskEnvelope
import io.github.catchow0.d2n.data.TaskEvents
import io.github.catchow0.d2n.data.TaskList
import io.github.catchow0.d2n.data.AccountsRequest
import io.github.catchow0.d2n.data.AddPlaylistAnswer
import io.github.catchow0.d2n.data.AlbumAnswer
import io.github.catchow0.d2n.data.ArtistAnswer
import io.github.catchow0.d2n.data.AutomationAnswer
import io.github.catchow0.d2n.data.AutomationRequest
import io.github.catchow0.d2n.data.DeezerMixesAnswer
import io.github.catchow0.d2n.data.DeleteAnswer
import io.github.catchow0.d2n.data.DownloadRequest
import io.github.catchow0.d2n.data.FollowAnswer
import io.github.catchow0.d2n.data.FollowMixRequest
import io.github.catchow0.d2n.data.IdsRequest
import io.github.catchow0.d2n.data.ImportAnswer
import io.github.catchow0.d2n.data.LibraryCheckAnswer
import io.github.catchow0.d2n.data.LibraryCheckRequest
import io.github.catchow0.d2n.data.LibrarySearchAnswer
import io.github.catchow0.d2n.data.LibraryStats
import io.github.catchow0.d2n.data.LinkRequest
import io.github.catchow0.d2n.data.MatchRequest
import io.github.catchow0.d2n.data.MixSettingsChange
import io.github.catchow0.d2n.data.MixesAnswer
import io.github.catchow0.d2n.data.NavidromeAccountsAnswer
import io.github.catchow0.d2n.data.NavidromeAnswer
import io.github.catchow0.d2n.data.NavidromePlaylistAnswer
import io.github.catchow0.d2n.data.PlaylistTracksAnswer
import io.github.catchow0.d2n.data.PlaylistsAnswer
import io.github.catchow0.d2n.data.Preview
import io.github.catchow0.d2n.data.RowAnswer
import io.github.catchow0.d2n.data.ScanRequest
import io.github.catchow0.d2n.data.SearchAnswer
import io.github.catchow0.d2n.data.SourceMatchRequest
import io.github.catchow0.d2n.data.TaskStarted
import io.github.catchow0.d2n.data.TrackDownloadRequest
import io.github.catchow0.d2n.data.ClearAnswer
import io.github.catchow0.d2n.data.DeezerProfileFields
import io.github.catchow0.d2n.data.DeezerProfilesAnswer
import io.github.catchow0.d2n.data.DevicesAnswer
import io.github.catchow0.d2n.data.DuplicateApply
import io.github.catchow0.d2n.data.DuplicateApplyAnswer
import io.github.catchow0.d2n.data.DuplicateReportAnswer
import io.github.catchow0.d2n.data.HelpAnswer
import io.github.catchow0.d2n.data.ImportPreview
import io.github.catchow0.d2n.data.ImportRequest
import io.github.catchow0.d2n.data.MuteRequest
import io.github.catchow0.d2n.data.MutedAnswer
import io.github.catchow0.d2n.data.NavidromeProfileFields
import io.github.catchow0.d2n.data.NavidromeProfilesAnswer
import io.github.catchow0.d2n.data.NotesAnswer
import io.github.catchow0.d2n.data.PasswordRequest
import io.github.catchow0.d2n.data.PlaysPage
import io.github.catchow0.d2n.data.Recap
import io.github.catchow0.d2n.data.RecapIndex
import io.github.catchow0.d2n.data.ReleasesAnswer
import io.github.catchow0.d2n.data.SecurityAnswer
import io.github.catchow0.d2n.data.SettingsAnswer
import io.github.catchow0.d2n.data.SettingsChange
import io.github.catchow0.d2n.data.StatsEntity
import io.github.catchow0.d2n.data.StatsOverview
import io.github.catchow0.d2n.data.StatsStatus
import io.github.catchow0.d2n.data.StatsTokenAnswer
import io.github.catchow0.d2n.data.StatsTokenRequest
import io.github.catchow0.d2n.data.SwitchPreviewAnswer
import io.github.catchow0.d2n.data.TestAnswer
import io.github.catchow0.d2n.data.TokenAnswer
import io.github.catchow0.d2n.data.WebhookAnswer
import io.github.catchow0.d2n.data.WebhookRequest
import io.github.catchow0.d2n.data.WebhookTestAnswer
import io.github.catchow0.d2n.data.CatboardAnswer
import io.github.catchow0.d2n.data.CodeAnswer
import io.github.catchow0.d2n.data.ForgotAnswer
import io.github.catchow0.d2n.data.ForgotRequest
import io.github.catchow0.d2n.data.HeirRequest
import io.github.catchow0.d2n.data.NewPassword
import io.github.catchow0.d2n.data.NewUser
import io.github.catchow0.d2n.data.ProfilesCleared
import io.github.catchow0.d2n.data.ProfilesRequest
import io.github.catchow0.d2n.data.SuperAdminCode
import io.github.catchow0.d2n.data.UserChange
import io.github.catchow0.d2n.data.UserNamesAnswer
import io.github.catchow0.d2n.data.UsersAnswer
import io.github.catchow0.d2n.data.UsersRequest
import okhttp3.MultipartBody

/** A D2nApi whose answers each test sets; a call nobody set fails the test.
 * It records the credentials it was sent, and the other calls in [calls]: the
 * screens' calls are answered by [replies], by method name. */
class FakeD2nApi : D2nApi {
    var onLogin: suspend (Credentials) -> SignedIn = { error("login was not expected") }
    var onSetup: suspend (Credentials) -> SignedIn = { error("setup was not expected") }
    var onInfo: suspend () -> ServerInfo = { error("info was not expected") }
    var onTasks: suspend () -> TaskList = { error("tasks was not expected") }
    var onCancel: suspend (String) -> CancelAnswer = { error("cancel was not expected") }
    var onLogout: suspend () -> SignedOut = { SignedOut(true) }
    var onApp: suspend () -> AppInfo = { error("app was not expected") }
    var onTask: suspend (String) -> TaskEnvelope = { error("task was not expected") }
    val sent = mutableListOf<Credentials>()
    val calls = mutableListOf<Pair<String, List<Any?>>>()
    val replies = mutableMapOf<String, suspend (List<Any?>) -> Any?>()

    @Suppress("UNCHECKED_CAST")
    private suspend fun <T> reply(name: String, vararg args: Any?): T {
        calls += name to args.toList()
        val handler = replies[name] ?: error("$name was not expected")
        return handler(args.toList()) as T
    }

    override suspend fun authStatus(): AuthStatus = AuthStatus("deezer-to-navidrome", 1, "required")
    override suspend fun login(body: Credentials): SignedIn = onLogin(body.also(sent::add))
    override suspend fun setup(body: Credentials): SignedIn = onSetup(body.also(sent::add))
    override suspend fun logout(): SignedOut = onLogout()
    override suspend fun info(): ServerInfo = onInfo()
    override suspend fun tasks(changedSince: Double?): TaskList = onTasks()
    override suspend fun task(id: String): TaskEnvelope = onTask(id)
    override suspend fun taskEvents(id: String, after: Int, wait: Int): TaskEvents = error("taskEvents was not expected")
    override suspend fun cancelTask(id: String): CancelAnswer = onCancel(id)
    override suspend fun app(): AppInfo = onApp()

    override suspend fun playlists(): PlaylistsAnswer = reply("playlists")
    override suspend fun addPlaylist(body: LinkRequest): AddPlaylistAnswer = reply("addPlaylist", body)
    override suspend fun importPlaylist(file: MultipartBody.Part): ImportAnswer = reply("importPlaylist", file)
    override suspend fun deletePlaylist(id: String): DeleteAnswer = reply("deletePlaylist", id)
    override suspend fun playlistTracks(id: String): PlaylistTracksAnswer = reply("playlistTracks", id)
    override suspend fun playlistNavidrome(id: String): NavidromeAnswer = reply("playlistNavidrome", id)
    override suspend fun playlistAccounts(id: String, body: AccountsRequest): NavidromeAnswer = reply("playlistAccounts", id, body)
    override suspend fun playlistAutomation(id: String, body: AutomationRequest): AutomationAnswer = reply("playlistAutomation", id, body)
    override suspend fun scanPlaylist(id: String, body: ScanRequest): TaskStarted = reply("scanPlaylist", id, body)
    override suspend fun downloadMissing(id: String): TaskStarted = reply("downloadMissing", id)
    override suspend fun matchTrack(id: String, body: MatchRequest): RowAnswer = reply("matchTrack", id, body)
    override suspend fun sourceMatch(id: String, body: SourceMatchRequest): RowAnswer = reply("sourceMatch", id, body)
    override suspend fun publishPlaylist(id: String): NavidromeAnswer = reply("publishPlaylist", id)
    override suspend fun playlistOrder(id: String): OrderAnswer = reply("playlistOrder", id)
    override suspend fun proposeOrder(id: String, body: ProposeRequest): TaskStarted = reply("proposeOrder", id, body)
    override suspend fun saveOrderDraft(id: String, body: DraftRequest): OrderAnswer = reply("saveOrderDraft", id, body)
    override suspend fun publishOrder(id: String): OrderAnswer = reply("publishOrder", id)
    override suspend fun discardOrder(id: String): OrderAnswer = reply("discardOrder", id)
    override suspend fun resetOrder(id: String): OrderAnswer = reply("resetOrder", id)
    override suspend fun analyseLibrarySound(): TaskStarted = reply("analyseLibrarySound")
    override suspend fun saveOrderGenre(id: String, body: GenreRequest): OrderAnswer = reply("saveOrderGenre", id, body)
    override suspend fun resetNavidromeOrder(account: String, id: String): OrderAnswer = reply("resetNavidromeOrder", account, id)
    override suspend fun saveNavidromeOrderGenre(account: String, id: String, body: GenreRequest): OrderAnswer = reply("saveNavidromeOrderGenre", account, id, body)
    override suspend fun saveOrderCurve(id: String, body: CurveRequest): OrderAnswer = reply("saveOrderCurve", id, body)
    override suspend fun orderSuggestions(id: String): SuggestionsAnswer = reply("orderSuggestions", id)
    override suspend fun fillOrder(id: String, body: FillRequest): OrderAnswer = reply("fillOrder", id, body)
    override suspend fun navidromePlaylist(account: String, id: String): NavidromePlaylistAnswer = reply("navidromePlaylist", account, id)
    override suspend fun navidromeOrder(account: String, id: String): OrderAnswer = reply("navidromeOrder", account, id)
    override suspend fun proposeNavidromeOrder(account: String, id: String, body: ProposeRequest): TaskStarted = reply("proposeNavidromeOrder", account, id, body)
    override suspend fun saveNavidromeOrderDraft(account: String, id: String, body: DraftRequest): OrderAnswer = reply("saveNavidromeOrderDraft", account, id, body)
    override suspend fun publishNavidromeOrder(account: String, id: String): OrderAnswer = reply("publishNavidromeOrder", account, id)
    override suspend fun discardNavidromeOrder(account: String, id: String): OrderAnswer = reply("discardNavidromeOrder", account, id)
    override suspend fun saveNavidromeOrderCurve(account: String, id: String, body: CurveRequest): OrderAnswer = reply("saveNavidromeOrderCurve", account, id, body)
    override suspend fun navidromeOrderSuggestions(account: String, id: String): SuggestionsAnswer = reply("navidromeOrderSuggestions", account, id)
    override suspend fun fillNavidromeOrder(account: String, id: String, body: FillRequest): OrderAnswer = reply("fillNavidromeOrder", account, id, body)
    override suspend fun navidromeAccounts(): NavidromeAccountsAnswer = reply("navidromeAccounts")
    override suspend fun search(query: String, type: String): SearchAnswer = reply("search", query, type)
    override suspend fun album(id: String): AlbumAnswer = reply("album", id)
    override suspend fun artist(id: String): ArtistAnswer = reply("artist", id)
    override suspend fun preview(trackId: String): Preview = reply("preview", trackId)
    override suspend fun download(body: DownloadRequest): TaskStarted = reply("download", body)
    override suspend fun downloadTrack(trackId: String, body: TrackDownloadRequest): TaskStarted = reply("downloadTrack", trackId, body)
    override suspend fun libraryStats(): LibraryStats = reply("libraryStats")
    override suspend fun librarySearch(query: String): LibrarySearchAnswer = reply("librarySearch", query)
    override suspend fun libraryCheck(body: LibraryCheckRequest): LibraryCheckAnswer = reply("libraryCheck", body)
    override suspend fun refreshLibrary(): TaskStarted = reply("refreshLibrary")
    override suspend fun mixes(): MixesAnswer = reply("mixes")
    override suspend fun mixSettings(body: MixSettingsChange): MixesAnswer = reply("mixSettings", body)
    override suspend fun generateMixes(): TaskStarted = reply("generateMixes")
    override suspend fun keepTrack(deezerId: String): MixesAnswer = reply("keepTrack", deezerId)
    override suspend fun removeTrack(deezerId: String): MixesAnswer = reply("removeTrack", deezerId)
    override suspend fun restoreTrack(deezerId: String): MixesAnswer = reply("restoreTrack", deezerId)
    override suspend fun keepPending(body: IdsRequest): MixesAnswer = reply("keepPending", body)
    override suspend fun emptyTrash(): MixesAnswer = reply("emptyTrash")
    override suspend fun fixMetadata(): TaskStarted = reply("fixMetadata")
    override suspend fun undoMetadata(): TaskStarted = reply("undoMetadata")
    override suspend fun settings(): SettingsAnswer = reply("settings")
    override suspend fun saveSettings(body: SettingsChange): SettingsAnswer = reply("saveSettings", body)
    override suspend fun clear(what: String): ClearAnswer = reply("clear", what)
    override suspend fun navidromeProfiles(): NavidromeProfilesAnswer = reply("navidromeProfiles")
    override suspend fun createNavidromeProfile(body: NavidromeProfileFields): NavidromeProfilesAnswer = reply("createNavidromeProfile", body)
    override suspend fun updateNavidromeProfile(id: String, body: NavidromeProfileFields): NavidromeProfilesAnswer = reply("updateNavidromeProfile", id, body)
    override suspend fun deleteNavidromeProfile(id: String): NavidromeProfilesAnswer = reply("deleteNavidromeProfile", id)
    override suspend fun defaultNavidromeProfile(id: String): NavidromeProfilesAnswer = reply("defaultNavidromeProfile", id)
    override suspend fun testNavidromeProfile(id: String): NavidromeProfilesAnswer = reply("testNavidromeProfile", id)
    override suspend fun testNavidromeFields(body: NavidromeProfileFields): TestAnswer = reply("testNavidromeFields", body)
    override suspend fun switchPreview(id: String): SwitchPreviewAnswer = reply("switchPreview", id)
    override suspend fun switchToUser(id: String): TaskStarted = reply("switchToUser", id)
    override suspend fun deezerProfiles(): DeezerProfilesAnswer = reply("deezerProfiles")
    override suspend fun createDeezerProfile(body: DeezerProfileFields): DeezerProfilesAnswer = reply("createDeezerProfile", body)
    override suspend fun updateDeezerProfile(id: String, body: DeezerProfileFields): DeezerProfilesAnswer = reply("updateDeezerProfile", id, body)
    override suspend fun deleteDeezerProfile(id: String): DeezerProfilesAnswer = reply("deleteDeezerProfile", id)
    override suspend fun defaultDeezerProfile(id: String): DeezerProfilesAnswer = reply("defaultDeezerProfile", id)
    override suspend fun downloadDeezerProfile(id: String): DeezerProfilesAnswer = reply("downloadDeezerProfile", id)
    override suspend fun checkDeezerProfile(id: String): DeezerProfilesAnswer = reply("checkDeezerProfile", id)
    override suspend fun security(): SecurityAnswer = reply("security")
    override suspend fun changePassword(body: PasswordRequest): Unit = reply("changePassword", body)
    override suspend fun newApiToken(): TokenAnswer = reply("newApiToken")
    override suspend fun setWebhook(body: WebhookRequest): WebhookAnswer = reply("setWebhook", body)
    override suspend fun removeWebhook(): WebhookAnswer = reply("removeWebhook")
    override suspend fun testWebhook(): WebhookTestAnswer = reply("testWebhook")
    override suspend fun devices(): DevicesAnswer = reply("devices")
    override suspend fun revokeDevice(id: String): Unit = reply("revokeDevice", id)
    override suspend fun statsStatus(): StatsStatus = reply("statsStatus")
    override suspend fun importStats(body: ImportRequest): TaskStarted = reply("importStats", body)
    override suspend fun previewStatsImport(): ImportPreview = reply("previewStatsImport")
    override suspend fun setStatsToken(body: StatsTokenRequest): StatsTokenAnswer = reply("setStatsToken", body)
    override suspend fun deleteStatsToken(): Unit = reply("deleteStatsToken")
    override suspend fun rebuildLibrary(): TaskStarted = reply("rebuildLibrary")
    override suspend fun repairDownloads(): TaskStarted = reply("repairDownloads")
    override suspend fun scanDuplicates(): TaskStarted = reply("scanDuplicates")
    override suspend fun duplicates(): DuplicateReportAnswer = reply("duplicates")
    override suspend fun applyDuplicates(body: DuplicateApply): DuplicateApplyAnswer = reply("applyDuplicates", body)
    override suspend fun notes(): NotesAnswer = reply("notes")
    override suspend fun notesSeen(): Unit = reply("notesSeen")
    override suspend fun help(): HelpAnswer = reply("help")
    override suspend fun statsOverview(period: String, key: String, tz: String): StatsOverview = reply("statsOverview", period, key, tz)
    override suspend fun recaps(tz: String): RecapIndex = reply("recaps", tz)
    override suspend fun recap(kind: String, key: String, tz: String): Recap = reply("recap", kind, key, tz)
    override suspend fun statsEntity(kind: String, id: Long, tz: String): StatsEntity = reply("statsEntity", kind, id, tz)
    override suspend fun plays(query: String, page: Int): PlaysPage = reply("plays", query, page)
    override suspend fun releases(): ReleasesAnswer = reply("releases")
    override suspend fun refreshReleases(): TaskStarted = reply("refreshReleases")
    override suspend fun muteArtist(body: MuteRequest): MutedAnswer = reply("muteArtist", body)
    override suspend fun deezerMixes(): DeezerMixesAnswer = reply("deezerMixes")
    override suspend fun followMix(body: FollowMixRequest): FollowAnswer = reply("followMix", body)
    override suspend fun firstPassword(body: NewPassword): SignedIn = reply("firstPassword", body)
    override suspend fun forgot(body: ForgotRequest): ForgotAnswer = reply("forgot", body)
    override suspend fun forgotSuperAdmin(): SuperAdminCode = reply("forgotSuperAdmin")
    override suspend fun shareDeezerProfile(id: String, body: UsersRequest): DeezerProfilesAnswer = reply("shareDeezerProfile", id, body)
    override suspend fun userNames(): UserNamesAnswer = reply("userNames")
    override suspend fun newRecoveryCode(): CodeAnswer = reply("newRecoveryCode")
    override suspend fun setCatboardProfiles(body: ProfilesRequest): CatboardAnswer = reply("setCatboardProfiles", body)
    override suspend fun clearProfiles(what: String): ProfilesCleared = reply("clearProfiles", what)
    override suspend fun users(): UsersAnswer = reply("users")
    override suspend fun createUser(body: NewUser): UsersAnswer = reply("createUser", body)
    override suspend fun updateUser(id: String, body: UserChange): UsersAnswer = reply("updateUser", id, body)
    override suspend fun deleteUser(id: String, body: HeirRequest): UsersAnswer = reply("deleteUser", id, body)
    override suspend fun setUserPassword(id: String, body: NewPassword): UsersAnswer = reply("setUserPassword", id, body)
    override suspend fun newUserRecoveryCode(id: String): CodeAnswer = reply("newUserRecoveryCode", id)
}
