"""Load the installed Whisper checkpoints on the CPU, without a network path."""

from pathlib import Path


def load(path):
    """Avoid filling hundreds of millions of parameters with random weights.

    The pinned PyTorch build supports a thread-local construction context.
    Let Whisper create its own masks, positions and alignment buffers normally.
    Only skip random parameter initializers. Strict loading must succeed before
    the model can be used. No hooks or modified globals survive construction.
    """
    import torch
    import whisper

    file = Path(path)
    if not file.is_file():
        raise FileNotFoundError(f"Missing {file.name}. Install or repair the lyric reader in Models.")
    if not hasattr(torch.overrides, "TorchFunctionMode"):
        return whisper.load_model(str(file), device="cpu")

    random_init = (torch.nn.init.uniform_, torch.nn.init.kaiming_uniform_, torch.nn.init.normal_)

    class FromCheckpoint(torch.overrides.TorchFunctionMode):
        def __torch_function__(self, func, types, args=(), kwargs=None):
            kwargs = kwargs or {}
            if func in random_init:
                tensor = args[0] if args else kwargs.get("tensor")
                if isinstance(tensor, torch.nn.Parameter):
                    return tensor
            return func(*args, **kwargs)

    # Legacy archives use a regular copy. A mapped checkpoint lets the
    # OS reclaim source pages during construction.
    with file.open("rb") as stream:
        mapped = stream.read(4) == b"PK\x03\x04"
    checkpoint = torch.load(file, map_location="cpu", weights_only=True, mmap=mapped)
    dims = whisper.ModelDimensions(**checkpoint["dims"])
    with FromCheckpoint():
        model = whisper.Whisper(dims)
    state = checkpoint["model_state_dict"]
    linear = getattr(getattr(whisper, "model", None), "Linear", None)
    if not mapped or linear is None:
        model.load_state_dict(state, strict=True)
        return model

    # The pinned Whisper Linear upcasts its weight before multiplying.
    # Keep encoder matrices in checkpoint precision between float32 calls.
    # Preconvert the decoder, reused at every token. Restore contiguous
    # layout for both. Transposed weights can change CPU token scores.
    matrices = {
        name + ".weight" for name, layer in model.named_modules()
        if name.startswith("encoder.") and type(layer) is linear
    }
    for key, target in model.state_dict().items():
        if key in state:
            source = state[key]
            if key in matrices and source.dtype == torch.float16:
                state[key] = source.contiguous()
            else:
                state[key] = source.to(dtype=target.dtype, memory_format=torch.contiguous_format).contiguous()
    model.load_state_dict(state, strict=True, assign=True)
    return model
