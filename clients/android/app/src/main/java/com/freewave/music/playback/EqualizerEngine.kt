package com.freewave.music.playback

import android.content.Context
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.audio.AudioProcessor.AudioFormat
import androidx.media3.common.audio.BaseAudioProcessor
import androidx.media3.common.util.UnstableApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.nio.ByteBuffer
import java.util.concurrent.atomic.AtomicIntegerArray
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sign
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.math.tanh

data class EqualizerPreset(
    val id: String,
    val label: String,
    val gains: FloatArray,
)

data class EqualizerState(
    val enabled: Boolean = false,
    val presetId: String = "flat",
    val bands: List<Float> = listOf(0f, 0f, 0f, 0f, 0f),
)

object EqualizerCatalog {
    const val BAND_COUNT = 5
    const val MIN_DB = -12f
    const val MAX_DB = 12f

    val FREQS = doubleArrayOf(60.0, 230.0, 910.0, 3600.0, 14000.0)
    val LABELS = listOf("60 Гц", "230 Гц", "910 Гц", "3.6 кГц", "14 кГц")

    val PRESETS = listOf(
        EqualizerPreset("flat", "Ровный", floatArrayOf(0f, 0f, 0f, 0f, 0f)),
        EqualizerPreset("bass", "Бас-буст", floatArrayOf(6f, 4f, 0f, 1f, 2f)),
        EqualizerPreset("rock", "Рок", floatArrayOf(4f, 2f, -1f, 3f, 4f)),
        EqualizerPreset("pop", "Поп", floatArrayOf(-1f, 2f, 4f, 2f, -1f)),
        EqualizerPreset("electronic", "Электроника", floatArrayOf(5f, 3f, 0f, 2f, 5f)),
        EqualizerPreset("vocal", "Вокал", floatArrayOf(-2f, 0f, 4f, 4f, 1f)),
        EqualizerPreset("night", "Ночной", floatArrayOf(2f, 1f, -1f, -2f, -3f)),
    )

    fun presetById(id: String): EqualizerPreset? = PRESETS.firstOrNull { it.id == id }

    fun presetLabel(id: String): String {
        if (id == "custom") return "Свой"
        return presetById(id)?.label ?: "Свой"
    }
}

internal data class BiquadCoeffs(
    val b0: Double = 1.0,
    val b1: Double = 0.0,
    val b2: Double = 0.0,
    val a1: Double = 0.0,
    val a2: Double = 0.0,
) {
    companion object {
        val IDENTITY = BiquadCoeffs()

        fun design(bandIdx: Int, sampleRate: Double, gainDb: Double): BiquadCoeffs {
            if (abs(gainDb) < 0.05 || sampleRate < 8000.0) return IDENTITY
            val f0 = min(EqualizerCatalog.FREQS[bandIdx], sampleRate * 0.45)
            val a = 10.0.pow(gainDb / 40.0)
            val w0 = 2.0 * PI * f0 / sampleRate
            val cosW0 = cos(w0)
            val sinW0 = sin(w0)

            val b0: Double
            val b1: Double
            val b2: Double
            val a0: Double
            val a1: Double
            val a2: Double

            when (bandIdx) {
                0 -> {
                    val alpha = sinW0 / sqrt(2.0)
                    val beta = 2.0 * sqrt(a) * alpha
                    b0 = a * ((a + 1.0) - (a - 1.0) * cosW0 + beta)
                    b1 = 2.0 * a * ((a - 1.0) - (a + 1.0) * cosW0)
                    b2 = a * ((a + 1.0) - (a - 1.0) * cosW0 - beta)
                    a0 = (a + 1.0) + (a - 1.0) * cosW0 + beta
                    a1 = -2.0 * ((a - 1.0) + (a + 1.0) * cosW0)
                    a2 = (a + 1.0) + (a - 1.0) * cosW0 - beta
                }
                4 -> {
                    val alpha = sinW0 / sqrt(2.0)
                    val beta = 2.0 * sqrt(a) * alpha
                    b0 = a * ((a + 1.0) + (a - 1.0) * cosW0 + beta)
                    b1 = -2.0 * a * ((a - 1.0) + (a + 1.0) * cosW0)
                    b2 = a * ((a + 1.0) + (a - 1.0) * cosW0 - beta)
                    a0 = (a + 1.0) - (a - 1.0) * cosW0 + beta
                    a1 = 2.0 * ((a - 1.0) - (a + 1.0) * cosW0)
                    a2 = (a + 1.0) - (a - 1.0) * cosW0 - beta
                }
                else -> {
                    val alpha = sinW0 / 2.0
                    b0 = 1.0 + alpha * a
                    b1 = -2.0 * cosW0
                    b2 = 1.0 - alpha * a
                    a0 = 1.0 + alpha / a
                    a1 = -2.0 * cosW0
                    a2 = 1.0 - alpha / a
                }
            }
            if (abs(a0) < 1e-12) return IDENTITY
            val inv = 1.0 / a0
            return BiquadCoeffs(b0 * inv, b1 * inv, b2 * inv, a1 * inv, a2 * inv)
        }
    }
}

class EqualizerEngine(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("hm_player", Context.MODE_PRIVATE)

    @Volatile
    internal var enabledAtomic: Boolean = false
    internal val gainsTenths = AtomicIntegerArray(EqualizerCatalog.BAND_COUNT)
    internal val revision = AtomicLong(1L)

    private val _state = MutableStateFlow(EqualizerState())
    val state: StateFlow<EqualizerState> = _state.asStateFlow()

    init {
        val en = prefs.getBoolean("eq_enabled", false)
        val preset = prefs.getString("eq_preset", "flat") ?: "flat"
        val raw = prefs.getString("eq_bands", null)
        val parsed = raw?.split(",")?.mapNotNull { it.trim().toFloatOrNull()?.coerceIn(EqualizerCatalog.MIN_DB, EqualizerCatalog.MAX_DB) }
        val bands = if (parsed != null && parsed.size == EqualizerCatalog.BAND_COUNT) {
            parsed
        } else {
            List(EqualizerCatalog.BAND_COUNT) { 0f }
        }
        enabledAtomic = en
        for (i in 0 until EqualizerCatalog.BAND_COUNT) {
            gainsTenths.set(i, (bands[i] * 10f).roundToInt())
        }
        _state.value = EqualizerState(en, preset, bands)
        revision.incrementAndGet()
    }

    private fun save(st: EqualizerState) {
        _state.value = st
        enabledAtomic = st.enabled
        for (i in 0 until EqualizerCatalog.BAND_COUNT) {
            gainsTenths.set(i, (st.bands[i] * 10f).roundToInt())
        }
        revision.incrementAndGet()
        prefs.edit()
            .putBoolean("eq_enabled", st.enabled)
            .putString("eq_preset", st.presetId)
            .putString("eq_bands", st.bands.joinToString(",") { "%.1f".format(java.util.Locale.US, it) })
            .apply()
    }

    fun setEnabled(enabled: Boolean) {
        save(_state.value.copy(enabled = enabled))
    }

    fun setBand(index: Int, gainDb: Float) {
        if (index !in 0 until EqualizerCatalog.BAND_COUNT) return
        val snapped = ((gainDb.coerceIn(EqualizerCatalog.MIN_DB, EqualizerCatalog.MAX_DB)) * 2f).roundToInt() / 2f
        val next = _state.value.bands.toMutableList()
        next[index] = snapped
        save(EqualizerState(enabled = true, presetId = "custom", bands = next))
    }

    fun applyPreset(id: String) {
        val p = EqualizerCatalog.presetById(id) ?: return
        save(EqualizerState(enabled = true, presetId = p.id, bands = p.gains.toList()))
    }

    fun reset() {
        save(EqualizerState(enabled = _state.value.enabled, presetId = "flat", bands = List(EqualizerCatalog.BAND_COUNT) { 0f }))
    }

    fun frequencyResponseDb(bands: List<Float>, freqHz: Double, sampleRate: Double = 44100.0): Float {
        val w = 2.0 * PI * freqHz / sampleRate
        val cos1 = cos(w)
        val sin1 = sin(w)
        val cos2 = cos(2.0 * w)
        val sin2 = sin(2.0 * w)
        var magSq = 1.0
        for (i in 0 until EqualizerCatalog.BAND_COUNT) {
            val g = bands.getOrElse(i) { 0f }.toDouble()
            val c = BiquadCoeffs.design(i, sampleRate, g)
            val nr = c.b0 + c.b1 * cos1 + c.b2 * cos2
            val ni = -c.b1 * sin1 - c.b2 * sin2
            val dr = 1.0 + c.a1 * cos1 + c.a2 * cos2
            val di = -c.a1 * sin1 - c.a2 * sin2
            val num = nr * nr + ni * ni
            val den = max(1e-18, dr * dr + di * di)
            magSq *= num / den
        }
        return (10.0 * log10(max(1e-12, magSq))).toFloat().coerceIn(EqualizerCatalog.MIN_DB, EqualizerCatalog.MAX_DB)
    }
}

@OptIn(UnstableApi::class)
class EqAudioProcessor(private val engine: EqualizerEngine) : BaseAudioProcessor() {
    private var channels = 2
    private var sampleRate = 44100.0
    private var seenRev = -1L
    private var active = false
    private var preamp = 1.0
    private val coeffs = Array(EqualizerCatalog.BAND_COUNT) { BiquadCoeffs.IDENTITY }
    private var z1 = Array(2) { DoubleArray(EqualizerCatalog.BAND_COUNT) }
    private var z2 = Array(2) { DoubleArray(EqualizerCatalog.BAND_COUNT) }

    override fun onConfigure(inputAudioFormat: AudioFormat): AudioFormat {
        if (inputAudioFormat.encoding != C.ENCODING_PCM_16BIT &&
            inputAudioFormat.encoding != C.ENCODING_PCM_FLOAT
        ) {
            return AudioFormat.NOT_SET
        }
        channels = max(1, inputAudioFormat.channelCount)
        sampleRate = max(8000, inputAudioFormat.sampleRate).toDouble()
        z1 = Array(channels) { DoubleArray(EqualizerCatalog.BAND_COUNT) }
        z2 = Array(channels) { DoubleArray(EqualizerCatalog.BAND_COUNT) }
        seenRev = -1L
        return inputAudioFormat
    }

    private fun syncParamsIfNeeded() {
        val rev = engine.revision.get()
        if (rev == seenRev) return
        seenRev = rev
        val en = engine.enabledAtomic
        var anyNonZero = false
        var maxBoost = 0.0
        for (i in 0 until EqualizerCatalog.BAND_COUNT) {
            val db = engine.gainsTenths.get(i) / 10.0
            if (abs(db) >= 0.05) anyNonZero = true
            if (db > maxBoost) maxBoost = db
            coeffs[i] = BiquadCoeffs.design(i, sampleRate, db)
        }
        active = en && anyNonZero
        preamp = if (maxBoost <= 0.05) 1.0 else 10.0.pow((-0.45 * maxBoost) / 20.0)
        if (!active) clearDelayLines()
    }

    private fun clearDelayLines() {
        for (c in z1.indices) {
            z1[c].fill(0.0)
            z2[c].fill(0.0)
        }
    }

    private fun processSample(ch: Int, raw: Double): Double {
        var x = raw * preamp
        val cz1 = z1[ch]
        val cz2 = z2[ch]
        for (b in 0 until EqualizerCatalog.BAND_COUNT) {
            val c = coeffs[b]
            val y = c.b0 * x + cz1[b]
            cz1[b] = c.b1 * x - c.a1 * y + cz2[b]
            cz2[b] = c.b2 * x - c.a2 * y
            x = y
        }
        if (!x.isFinite()) return 0.0
        val ax = abs(x)
        return if (ax <= 0.90) {
            x
        } else {
            sign(x) * (0.90 + 0.10 * tanh((ax - 0.90) / 0.10))
        }
    }

    override fun queueInput(inputBuffer: ByteBuffer) {
        val remaining = inputBuffer.remaining()
        if (remaining == 0) return

        syncParamsIfNeeded()
        val out = replaceOutputBuffer(remaining)
        if (!active) {
            out.put(inputBuffer)
            out.flip()
            return
        }

        val chCount = channels
        if (inputAudioFormat.encoding == C.ENCODING_PCM_16BIT) {
            val totalSamples = remaining / 2
            var ch = 0
            for (i in 0 until totalSamples) {
                val raw = inputBuffer.short.toDouble() / 32768.0
                val y = processSample(ch, raw)
                val pcm = (y * 32767.0).roundToInt().coerceIn(-32768, 32767).toShort()
                out.putShort(pcm)
                ch += 1
                if (ch >= chCount) ch = 0
            }
        } else {
            val totalSamples = remaining / 4
            var ch = 0
            for (i in 0 until totalSamples) {
                val raw = inputBuffer.float.toDouble()
                val y = processSample(ch, raw)
                out.putFloat(y.toFloat())
                ch += 1
                if (ch >= chCount) ch = 0
            }
        }
        out.flip()
    }

    override fun onFlush() {
        clearDelayLines()
    }

    override fun onReset() {
        clearDelayLines()
        seenRev = -1L
    }
}
