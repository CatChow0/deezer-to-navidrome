package io.github.catchow0.d2n.ui.playlists

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Test

class MovedTest {
    private val tracks = listOf("a", "b", "c", "d")

    @Test
    fun `a track moves up and down, the others keep their order`() {
        assertEquals(listOf("a", "c", "b", "d"), tracks.moved(2, 1))
        assertEquals(listOf("b", "c", "a", "d"), tracks.moved(0, 2))
    }

    @Test
    fun `a move past either end changes nothing`() {
        assertSame(tracks, tracks.moved(0, -1))
        assertSame(tracks, tracks.moved(3, 4))
        assertSame(tracks, tracks.moved(1, 1))
    }
}
