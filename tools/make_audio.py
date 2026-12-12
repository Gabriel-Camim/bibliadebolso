"""Gera as trilhas sonoras ambientes do bibliadebolso.com.

Tudo é síntese própria (ondas senoidais, envelopes e reverberação calculados aqui), com notas e progressões escritas
para este projeto. Nenhuma amostra, gravação ou trecho de música de terceiros é usado, então não há direitos autorais
de terceiros: as faixas são nossas.

Uso:  python tools/make_audio.py            (grava static/audio/*.m4a; precisa do ffmpeg)
      python tools/make_audio.py --wav-only (só os .wav em /tmp, para ouvir ou inspecionar)

Cada faixa dura 24 compassos a 60 bpm (96 s) e fecha em laço sem emenda: a cauda da reverberação é dobrada sobre o início.
"""
import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, fftconvolve, sosfilt

SR = 44100
BPM = 60
BEAT = 60 / BPM
BAR = 4 * BEAT
BARS = 24
LENGTH = BARS * BAR
OUT = Path(__file__).resolve().parent.parent / "static" / "audio"


def midi(note):
    return 440.0 * 2 ** ((note - 69) / 12)


def env(n, attack, release, curve=2.0):
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1) ** curve
    r = np.clip((n / SR - t) / max(release, 1e-4), 0, 1) ** curve
    return a * r


def lowpass(x, hz, order=2):
    return sosfilt(butter(order, hz, "low", fs=SR, output="sos"), x)


def pad_voice(freq, dur, rng):
    """Veludo de ondas: três osciladores levemente desafinados por nota, com ataque e saída lentos."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    sig = np.zeros(n)
    for detune, amp in ((0.0, 1.0), (0.0035, 0.7), (-0.0042, 0.7)):
        f = freq * (1 + detune)
        phase = rng.uniform(0, 2 * np.pi)
        wobble = 1 + 0.0009 * np.sin(2 * np.pi * rng.uniform(0.08, 0.2) * t + rng.uniform(0, 6))
        sig += amp * (np.sin(2 * np.pi * f * wobble * t + phase) + 0.28 * np.sin(4 * np.pi * f * t + phase) + 0.1 * np.sin(6 * np.pi * f * t))
    return sig * env(n, 2.2, 2.8, 1.6)


def bell_voice(freq, dur, bright=1.0):
    """Sino/kalimba: parciais um pouco inharmônicos que se apagam em velocidades diferentes."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    sig = np.zeros(n)
    for ratio, amp, decay in ((1.0, 1.0, 1.7), (2.0, 0.42, 2.6), (2.76, 0.24 * bright, 3.8), (4.07, 0.11 * bright, 5.5), (5.4, 0.05 * bright, 7.5)):
        sig += amp * np.sin(2 * np.pi * freq * ratio * t) * np.exp(-decay * t)
    click = np.exp(-60 * t) * 0.08
    return (sig + click * np.sin(2 * np.pi * freq * 3 * t)) * env(n, 0.003, 0.35)


def choir_voice(freq, dur, rng):
    """Coro suave: harmônicos com ênfase de vogal aberta ("ah"), vibrato lento que entra devagar e duas vozes levemente desafinadas."""
    n = int(dur * SR)
    t = np.arange(n) / SR
    sig = np.zeros(n)
    for detune in (0.0, 0.0045):
        f = freq * (1 + detune)
        vib = 1 + 0.005 * np.sin(2 * np.pi * rng.uniform(4.6, 5.6) * t + rng.uniform(0, 6)) * np.clip(t / 2.5, 0, 1)
        phase = 2 * np.pi * np.cumsum(f * vib) / SR
        for k in range(1, 8):
            formant = 1 + 2.2 * np.exp(-(((k * f) - 800) / 260) ** 2) + 1.2 * np.exp(-(((k * f) - 1150) / 300) ** 2)
            sig += (formant / k ** 1.15) * np.sin(k * phase)
    return lowpass(sig, 3600) * env(n, 3.0, 3.6, 1.5)


def sub_voice(freq, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    return (np.sin(2 * np.pi * freq * t) + 0.18 * np.sin(4 * np.pi * freq * t)) * env(n, 1.4, 2.2, 1.5)


def air(rng, dur):
    """Respiração suave de fundo: ruído filtrado que sobe e desce devagar."""
    n = int(dur * SR)
    noise = lowpass(rng.normal(size=n), 1500)
    t = np.arange(n) / SR
    return noise * (0.5 + 0.5 * np.sin(2 * np.pi * t / (BAR * 3)))


def reverb(stereo, rng, seconds=3.6, wet=0.42):
    """Reverberação sintética: ruído em decaimento exponencial, diferente em cada canal."""
    n = int(seconds * SR)
    t = np.arange(n) / SR
    out = []
    for ch in range(2):
        ir = rng.normal(size=n) * np.exp(-t * 1.9)
        ir = lowpass(ir, 5200)
        ir[: int(0.012 * SR)] *= np.linspace(0, 1, int(0.012 * SR))
        ir /= np.sqrt(np.sum(ir ** 2))
        out.append(fftconvolve(stereo[ch], ir)[: len(stereo[ch]) + n])
    out = np.stack(out)
    dry = np.pad(stereo, ((0, 0), (0, out.shape[1] - stereo.shape[1])))
    return dry * (1 - wet * 0.5) + out * wet


def place(buf, sig, start_s, pan=0.5, gain=1.0):
    i = int(start_s * SR)
    j = min(buf.shape[1], i + len(sig))
    if i >= buf.shape[1]:
        return
    seg = sig[: j - i] * gain
    buf[0, i:j] += seg * np.cos(pan * np.pi / 2)
    buf[1, i:j] += seg * np.sin(pan * np.pi / 2)


TRACKS = {
    # nome: (nota-base de cada compasso, acorde para o pad, notas da melodia, seed)
    "amanhecer": dict(
        title="Amanhecer", seed=11,
        chords=[  # Ré maior, depois Si menor, Sol lídio, Lá sus
            dict(bass=38, pad=[50, 57, 61, 64, 66], scale=[62, 64, 66, 69, 71, 73, 74, 76]),
            dict(bass=35, pad=[47, 54, 57, 61, 66], scale=[62, 64, 66, 69, 71, 73, 74, 76]),
            dict(bass=43, pad=[55, 59, 62, 66, 69], scale=[62, 64, 66, 67, 71, 74, 76, 78]),
            dict(bass=45, pad=[52, 57, 61, 64, 69], scale=[61, 64, 66, 69, 71, 73, 76, 78]),
        ]),
    "calmaria": dict(
        title="Calmaria", seed=23,
        chords=[  # Lá menor 9, Fá maior 9, Dó add9, Sol sus
            dict(bass=33, pad=[48, 55, 59, 64, 67], scale=[60, 62, 64, 67, 69, 72, 74, 76]),
            dict(bass=41, pad=[48, 53, 57, 64, 67], scale=[60, 62, 65, 67, 69, 72, 74, 77]),
            dict(bass=36, pad=[52, 55, 59, 62, 67], scale=[60, 62, 64, 67, 69, 72, 74, 76]),
            dict(bass=43, pad=[50, 55, 57, 62, 67], scale=[59, 62, 64, 67, 69, 71, 74, 76]),
        ]),
    "presenca": dict(
        title="Presença", seed=53, style="prayer",
        chords=[  # Ré, Lá com Dó#, Si menor 9, Sol maior 9: um acorde a cada dois compassos
            dict(bass=38, pad=[50, 57, 62, 66, 69], voice=[74, 78, 81], scale=[78, 81, 83, 86, 88]),
            dict(bass=37, pad=[49, 57, 61, 64, 69], voice=[73, 76, 81], scale=[76, 80, 81, 85, 88]),
            dict(bass=35, pad=[47, 54, 57, 61, 66], voice=[73, 78, 81], scale=[78, 81, 83, 85, 90]),
            dict(bass=43, pad=[55, 59, 62, 66, 69], voice=[74, 79, 83], scale=[74, 79, 81, 83, 86]),
        ]),
    "noite-estrelada": dict(
        title="Noite estrelada", seed=37,
        chords=[  # Mi bemol maior 9, Dó menor 9, Lá bemol maior 7, Si bemol sus2
            dict(bass=39, pad=[51, 58, 62, 65, 67], scale=[63, 65, 67, 70, 72, 74, 75, 79]),
            dict(bass=36, pad=[51, 55, 58, 62, 67], scale=[63, 65, 67, 70, 72, 74, 77, 79]),
            dict(bass=44, pad=[51, 56, 60, 63, 67], scale=[63, 65, 68, 70, 72, 75, 77, 79]),
            dict(bass=46, pad=[53, 58, 60, 65, 70], scale=[63, 65, 67, 70, 72, 74, 77, 82]),
        ]),
}


def render(name, spec):
    rng = np.random.default_rng(spec["seed"])
    total = LENGTH + 4.5                                # sobra para a cauda e a emenda do laço
    buf = np.zeros((2, int(total * SR)))
    chords = spec["chords"]
    for bar in range(BARS):
        if spec.get("style") == "prayer":
            if bar % 2:
                continue
            chord = chords[(bar // 2) % 4]
            rnd = bar // 4
            start = bar * BAR
            for k, note in enumerate(chord["pad"]):
                place(buf, pad_voice(midi(note), 2 * BAR + 3.6, rng), max(start - 0.8, 0.0), pan=0.2 + 0.6 * (k / 4), gain=0.075)
            if rnd in (1, 2, 3, 4):
                place(buf, sub_voice(midi(chord["bass"]), 2 * BAR + 1.8), start, 0.5, 0.22)
                for k, note in enumerate(chord["voice"]):
                    place(buf, choir_voice(midi(note), 2 * BAR + 3.4, rng), start + 0.25 * k, pan=0.3 + 0.2 * k, gain=0.05)
            if rnd in (2, 3, 4):
                for step in range(2):
                    note = int(rng.choice(chord["scale"]))
                    place(buf, bell_voice(midi(note), 6.0, 0.9), start + (1.5 + 3.5 * step) * BEAT + float(rng.uniform(0, 0.8)), pan=float(rng.uniform(0.3, 0.7)), gain=0.07)
            if rnd in (1, 3, 5) and bar % 4 == 0:
                place(buf, air(rng, BAR * 4 + 1.5)[: int((BAR * 4 + 1.5) * SR)] * env(int((BAR * 4 + 1.5) * SR), 3, 4), start, 0.5, 0.016)
            continue
        chord = chords[bar % 4]
        rnd = bar // 4                                  # 0..5: as camadas entram aos poucos e saem no fim, para o laço fechar
        start = bar * BAR
        # pad: toda a faixa, um acorde por compasso com sobreposição
        for k, note in enumerate(chord["pad"]):
            place(buf, pad_voice(midi(note), BAR + 3.2, rng), max(start - 0.6, 0.0), pan=0.25 + 0.5 * (k / 4), gain=0.07)
        if rnd in (1, 2, 3, 4):
            place(buf, sub_voice(midi(chord["bass"]), BAR + 1.4), start, 0.5, 0.2)
        if rnd in (2, 3, 4):                            # arpejo de kalimba, colcheias espaçadas
            order = [0, 2, 1, 3, 2, 4, 3, 1]
            for step in range(8):
                if rnd == 2 and step % 2:
                    continue
                note = chord["pad"][order[step] % len(chord["pad"])] + 12
                place(buf, bell_voice(midi(note), 3.2, 0.8), start + step * BEAT / 2, pan=0.3 + 0.4 * ((step % 4) / 3), gain=0.05)
        if rnd in (3, 4) and bar % 2 == 0:              # melodia esparsa, escolhida entre as notas da escala
            scale = chord["scale"]
            at = 0.0
            for dur in rng.choice([1.0, 1.5, 2.0], size=3):
                if at >= BAR * 2 - 1.5:
                    break
                note = int(rng.choice(scale[2:]))
                place(buf, bell_voice(midi(note), 4.5, 1.2), start + at, pan=float(rng.uniform(0.35, 0.65)), gain=0.075)
                at += dur * BEAT * 1.5
        if rnd in (1, 3, 5) and bar % 4 == 0:
            place(buf, air(rng, BAR * 4 + 1.5)[: int((BAR * 4 + 1.5) * SR)] * env(int((BAR * 4 + 1.5) * SR), 3, 4), start, 0.5, 0.018)
    wet = reverb(buf, rng)
    # Laço sem emenda: a cauda que passou do fim volta a soar no começo.
    n = int(LENGTH * SR)
    body, tail = wet[:, :n].copy(), wet[:, n:]
    body[:, : tail.shape[1]] += tail
    # Fecha o espectro grave (sem rumble) e normaliza para -3 dBFS de pico.
    sos = butter(2, 28, "high", fs=SR, output="sos")
    body = np.stack([sosfilt(sos, ch) for ch in body])
    body = body / np.max(np.abs(body)) * 0.708
    return body.T.astype(np.float32)


def main():
    wav_only = "--wav-only" in sys.argv
    OUT.mkdir(parents=True, exist_ok=True)
    only = [a for a in sys.argv[1:] if not a.startswith("--")]
    for name, spec in TRACKS.items():
        if only and name not in only:
            continue
        audio = render(name, spec)
        wav = Path("/tmp") / f"{name}.wav"
        wavfile.write(wav, SR, audio)
        print(f"{name}: {len(audio) / SR:.1f} s, pico {np.max(np.abs(audio)):.2f}")
        if not wav_only:
            target = OUT / f"{name}.m4a"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-af", "loudnorm=I=-21:TP=-2:LRA=7",
                            "-ar", "44100", "-c:a", "aac", "-b:a", "72k", "-movflags", "+faststart",
                            "-metadata", f"title={spec['title']}", "-metadata", "artist=bibliadebolso.com (sintese propria)", str(target)], check=True)
            print("  ->", target, f"{target.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
