package com.sonora.surround.audio

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.os.Process
import com.sonora.surround.network.ClockSync
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.abs

/**
 * Low-latency synchronized AudioTrack player for Android speakers & paired Bluetooth speakers.
 * Aligns incoming timestamped PCM16 frames against the NTP-synced Windows host clock using:
 *   1. Timestamped jitter queue
 *   2. Coarse frame drop/wait (> 45 ms drift)
 *   3. Smooth micro playback-rate slewing (±0.5%) for click-free < 5 ms phase lock
 */
class SyncAudioPlayer(
    private val clockSync: ClockSync,
    private val onTelemetry: (energy: Float, driftMs: Long, sampleRate: Int) -> Unit
) {
    private val queue = LinkedBlockingQueue<AudioFrame>(36)
    private val running = AtomicBoolean(false)
    private val bufferTargetMs = AtomicInteger(120)
    private val userDelayOffsetMs = AtomicInteger(0)
    private val lastDriftMs = AtomicLong(0)

    private var workerThread: Thread? = null
    private var audioTrack: AudioTrack? = null
    private var currentSampleRate = 48000

    fun setBufferTargetMs(ms: Int) {
        bufferTargetMs.set(ms.coerceIn(40, 400))
    }

    fun setUserDelayOffsetMs(ms: Int) {
        userDelayOffsetMs.set(ms.coerceIn(-250, 500))
    }

    fun start(sampleRate: Int = 48000) {
        if (running.getAndSet(true)) return
        currentSampleRate = sampleRate
        queue.clear()

        workerThread = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
            runAudioLoop(sampleRate)
        }, "SonoraAudioSyncThread").apply { start() }
    }

    fun enqueue(frame: AudioFrame) {
        if (!running.get()) return
        if (!queue.offer(frame)) {
            queue.poll()
            queue.offer(frame)
        }
    }

    fun stop() {
        running.set(false)
        workerThread?.interrupt()
        workerThread?.join(500)
        workerThread = null
        queue.clear()
        releaseTrack()
    }

    private fun buildTrack(sampleRate: Int): AudioTrack {
        val minBuf = AudioTrack.getMinBufferSize(
            sampleRate,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(3840)

        return AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build()
            )
            .setAudioFormat(
                AudioFormat.Builder()
                    .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                    .setSampleRate(sampleRate)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                    .build()
            )
            .setBufferSizeInBytes(minBuf * 2)
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
            .build()
    }

    private fun releaseTrack() {
        try {
            audioTrack?.pause()
            audioTrack?.flush()
            audioTrack?.release()
        } catch (_: Exception) {
        }
        audioTrack = null
    }

    private fun runAudioLoop(initialRate: Int) {
        var activeRate = initialRate
        var track = buildTrack(activeRate)
        audioTrack = track
        track.play()

        while (running.get()) {
            val frame = try {
                queue.poll(100, TimeUnit.MILLISECONDS)
            } catch (_: InterruptedException) {
                break
            } ?: continue

            if (frame.sampleRate != activeRate) {
                releaseTrack()
                activeRate = frame.sampleRate
                currentSampleRate = activeRate
                track = buildTrack(activeRate)
                audioTrack = track
                track.play()
            }

            // Target local playback wall-clock time for this PCM block
            val nowMs = System.currentTimeMillis()
            val targetLocalMs = frame.serverPtsMs - clockSync.offsetMs + bufferTargetMs.get() - userDelayOffsetMs.get()
            val waitMs = targetLocalMs - nowMs
            lastDriftMs.set(waitMs)

            // If frame is way too late (Wi-Fi spike or BT offset jump), skip stale packet cleanly
            if (waitMs < -55L) {
                continue
            }

            // If frame is significantly early, sleep briefly before writing into AudioTrack
            if (waitMs > 30L) {
                val sleepDuration = (waitMs - 18L).coerceAtMost(180L)
                try {
                    Thread.sleep(sleepDuration)
                } catch (_: InterruptedException) {
                    break
                }
            }

            // Micro-slew AudioTrack sample rate (±0.5%) to lock sub-5ms sync smoothly without clicks
            val desiredRate = when {
                waitMs < -6L -> (activeRate * 1.005).toInt()
                waitMs > 6L -> (activeRate * 0.995).toInt()
                abs(waitMs) <= 4L -> activeRate
                else -> activeRate
            }
            try {
                if (track.playbackRate != desiredRate) {
                    track.playbackRate = desiredRate
                }
                track.write(frame.pcm, 0, frame.pcm.size, AudioTrack.WRITE_BLOCKING)
            } catch (_: Exception) {
            }

            onTelemetry(frame.rmsEnergy, waitMs, activeRate)
        }

        releaseTrack()
    }
}
