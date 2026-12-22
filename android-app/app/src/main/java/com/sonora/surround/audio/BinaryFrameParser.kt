package com.sonora.surround.audio

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sqrt

data class AudioFrame(
    val seq: Long,
    val serverPtsMs: Long,
    val sampleRate: Int,
    val channels: Int,
    val flags: Int,
    val pcm: ShortArray,
    val rmsEnergy: Float
)

/**
 * Decodes Sonora Local 20-byte binary frames:
 *   [0..1]   "SN" magic
 *   [2..5]   uint32 big-endian sequence number
 *   [6..13]  uint64 big-endian server presentation timestamp (ms)
 *   [14..17] uint32 big-endian sample rate (Hz)
 *   [18]     uint8  channels
 *   [19]     uint8  flags
 *   [20..N]  int16 little-endian PCM samples
 */
object BinaryFrameParser {
    private const val HEADER_SIZE = 20

    fun parse(bytes: ByteArray): AudioFrame? {
        if (bytes.size <= HEADER_SIZE) return null
        if (bytes[0] != 'S'.code.toByte() || bytes[1] != 'N'.code.toByte()) return null

        val header = ByteBuffer.wrap(bytes, 0, HEADER_SIZE).order(ByteOrder.BIG_ENDIAN)
        header.position(2)
        val seq = header.int.toLong() and 0xFFFFFFFFL
        val ptsMs = header.long
        val sampleRate = header.int
        val channels = header.get().toInt() and 0xFF
        val flags = header.get().toInt() and 0xFF

        val sampleCount = (bytes.size - HEADER_SIZE) / 2
        val pcm = ShortArray(sampleCount)
        val payload = ByteBuffer.wrap(bytes, HEADER_SIZE, sampleCount * 2).order(ByteOrder.LITTLE_ENDIAN)

        var sumSq = 0.0
        for (i in 0 until sampleCount) {
            val s = payload.short
            pcm[i] = s
            val norm = s / 32768.0
            sumSq += norm * norm
        }
        val rms = sqrt(sumSq / sampleCount.coerceAtLeast(1)).toFloat()

        return AudioFrame(
            seq = seq,
            serverPtsMs = ptsMs,
            sampleRate = if (sampleRate > 0) sampleRate else 48000,
            channels = channels.coerceAtLeast(1),
            flags = flags,
            pcm = pcm,
            rmsEnergy = (rms * 3.4f).coerceIn(0f, 1f)
        )
    }
}
