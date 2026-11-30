import numpy as np
import onnxruntime as ort

from cv.models import asset


def session(directory, key, provider="cpu", options=None):
    if provider not in ("cpu", "coreml"):
        raise ValueError("unknown inference provider")
    options = options or ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.log_severity_level = 3
    providers = ["CPUExecutionProvider"]
    if provider == "coreml":
        if "CoreMLExecutionProvider" not in ort.get_available_providers():
            raise ValueError("CoreML provider unavailable")
        providers.insert(0, "CoreMLExecutionProvider")
    model = ort.InferenceSession(str(asset(directory, key)), options, providers=providers)
    model.disable_fallback()
    if model.get_providers()[0] != providers[0]:
        raise RuntimeError("requested inference provider did not initialize")
    return model


class Inference:
    def __init__(self, directory, key, provider="cpu"):
        self.session = session(directory, key, provider)
        self.input = self.session.get_inputs()[0].name

    def __call__(self, image):
        batch = np.ascontiguousarray(image.transpose(2, 0, 1)[None], dtype=np.float32)
        return self.session.run(None, {self.input: batch})[0]
