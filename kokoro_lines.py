"""Kokoro voice worker for the dramas. Runs on the processor, inside the D:\\AI-Video venv (needs kokoro-onnx).

Usage: python kokoro_lines.py request.json
request: {"models": folder with kokoro-v1.0.onnx and voices-v1.0.bin,
          "lines": [{"text": str, "voice": str, "speed": float, "output": wav path}]}
Kokoro's own synthetic voices only; never a clone of a real person's voice.
"""
import json
import sys
import wave
from pathlib import Path


def main(request_path):
    import numpy as np
    from kokoro_onnx import Kokoro

    request = json.loads(Path(request_path).read_text(encoding='utf-8'))
    models = Path(request['models'])
    kokoro = Kokoro(str(models / 'kokoro-v1.0.onnx'), str(models / 'voices-v1.0.bin'))
    for line in request['lines']:
        audio, rate = kokoro.create(line['text'], voice=line['voice'], speed=float(line.get('speed', 1)),
                                    lang='en-gb' if line['voice'].startswith('b') else 'en-us')
        if not len(audio) or not np.isfinite(audio).all():
            raise SystemExit(f"Kokoro returned no usable audio for {line['text']!r}")
        output = Path(line['output'])
        part = output.with_name(output.name + '.part')
        with wave.open(str(part), 'wb') as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes((np.clip(audio, -1, 1) * 32767).astype('<i2').tobytes())
        part.replace(output)


if __name__ == '__main__':
    main(sys.argv[1])
