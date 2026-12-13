SAMPLE_RATE = 16000
BLOCK_SIZE = 512


class AudioUnavailable(RuntimeError):
    pass


def get_audio():
    try:
        import sounddevice
    except Exception:
        raise AudioUnavailable("The local audio runtime could not be loaded.") from None
    return sounddevice


def check_audio_access(output_rate: int) -> dict[str, tuple[bool, str]]:
    """Open and close each default stream without starting it or moving samples."""
    try:
        audio = get_audio()
    except AudioUnavailable:
        return {
            name: (False, "Audio runtime unavailable. Check the sounddevice installation and audio drivers.")
            for name in ("Microphone", "Speakers")
        }

    results = {}
    for name in ("Microphone", "Speakers"):
        try:
            if name == "Microphone":
                stream = audio.InputStream(samplerate=SAMPLE_RATE, blocksize=BLOCK_SIZE, channels=1, dtype="float32")
            else:
                stream = audio.RawOutputStream(samplerate=output_rate, channels=1, dtype="int16", latency="low")
            stream.close()
        except (audio.PortAudioError, OSError, RuntimeError, ValueError):
            results[name] = (False, "Could not open or close the default stream. Check device selection and permissions.")
        else:
            results[name] = (True, "Opened and closed the default stream.")
    return results
