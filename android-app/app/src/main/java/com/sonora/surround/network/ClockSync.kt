package com.sonora.surround.network

import java.util.ArrayDeque

/**
 * NTP-style sliding-window clock offset estimator.
 * Keeps the lowest-RTT sample from the most recent window so Wi-Fi jitter spikes never skew sync.
 *
 * Offset convention: localWallMs + offsetMs ≈ serverWallMs
 */
class ClockSync(private val windowSize: Int = 10) {
    private data class Sample(val rttMs: Long, val offsetMs: Long)

    private val samples = ArrayDeque<Sample>()

    @Volatile
    var offsetMs: Long = 0L
        private set

    @Volatile
    var lastRttMs: Long = 0L
        private set

    @Synchronized
    fun recordPong(t0: Long, t1: Long, t2: Long, t3: Long) {
        val rtt = (t3 - t0).coerceAtLeast(0L)
        val offset = ((t1 - t0) + (t2 - t3)) / 2L
        lastRttMs = rtt

        samples.addLast(Sample(rtt, offset))
        while (samples.size > windowSize) {
            samples.removeFirst()
        }

        val best = samples.minByOrNull { it.rttMs }
        if (best != null) {
            offsetMs = best.offsetMs
        }
    }

    @Synchronized
    fun reset() {
        samples.clear()
        offsetMs = 0L
        lastRttMs = 0L
    }
}
