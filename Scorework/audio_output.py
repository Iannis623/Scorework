"""The final listening stage, shared by the desktop and mixer workers."""

from array import array
import ctypes as c

import platform_support as host

BLOCK = 512
FRAME = 8  # two little-endian float32 samples


def attenuate(data, previous, level):
    """Ramp volume changes across one block without modifying the source mix."""
    if previous is None or level == previous:
        if level == 100:
            return data
        if level == 0:
            return bytes(len(data))
        gain = level / 100
        return array("f", (sample * gain for sample in memoryview(data).cast("f"))).tobytes()

    samples = array("f", data)
    frames = len(samples) // 2
    for i in range(frames):
        gain = (previous + (level - previous) * (i + 1) / frames) / 100
        samples[2 * i] *= gain
        samples[2 * i + 1] *= gain
    return samples.tobytes()


class Device:
    """A short stereo float queue for listening only."""

    class Spec(c.Structure):
        _fields_ = [
            ("freq", c.c_int),
            ("format", c.c_uint16),
            ("channels", c.c_uint8),
            ("silence", c.c_uint8),
            ("samples", c.c_uint16),
            ("padding", c.c_uint16),
            ("size", c.c_uint32),
            ("callback", c.c_void_p),
            ("userdata", c.c_void_p),
        ]

    def __init__(self, rate):
        self.level = None
        s = self.s = c.CDLL(str(host.app_dir() / "env/SDL2.dll") if host.WINDOWS else "libSDL2-2.0.so.0")
        s.SDL_GetError.restype = c.c_char_p
        s.SDL_OpenAudioDevice.argtypes = [
            c.c_char_p,
            c.c_int,
            c.POINTER(self.Spec),
            c.c_void_p,
            c.c_int,
        ]
        s.SDL_OpenAudioDevice.restype = c.c_uint32
        s.SDL_QueueAudio.argtypes = [c.c_uint32, c.c_void_p, c.c_uint32]
        if s.SDL_InitSubSystem(0x10):
            self.fail()
        wanted = self.Spec(rate, 0x8120, 2, 0, BLOCK)
        self.id = s.SDL_OpenAudioDevice(None, 0, c.byref(wanted), None, 0)
        if not self.id:
            try:
                self.fail()
            finally:
                s.SDL_QuitSubSystem(0x10)
        s.SDL_PauseAudioDevice(self.id, 0)

    def fail(self):
        raise RuntimeError("Audio device: " + self.s.SDL_GetError().decode(errors="replace"))

    def write(self, block, volume=100):
        data = attenuate(bytes(block), self.level, volume)
        self.level = volume
        if self.s.SDL_QueueAudio(self.id, data, len(data)):
            self.fail()

    def queued(self):
        return self.s.SDL_GetQueuedAudioSize(self.id) // FRAME

    def clear(self):
        self.s.SDL_ClearQueuedAudio(self.id)
        self.level = None

    def close(self):
        self.s.SDL_CloseAudioDevice(self.id)
        self.s.SDL_QuitSubSystem(0x10)
