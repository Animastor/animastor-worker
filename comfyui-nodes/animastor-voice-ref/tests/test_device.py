# Run: python3 tests/test_device.py  (no ComfyUI, no faster-whisper needed — both stubbed)
# 1.1.0: faster-whisper on the CPU by default; GPU only via ANIMASTOR_WHISPER_DEVICE.
import os, sys, tempfile, types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.modules["folder_paths"] = types.SimpleNamespace(models_dir=tempfile.mkdtemp(prefix="vref-models-"))

LOADS = []          # every WhisperModel(...) construction
CUDA_PROBES = []    # every ctranslate2.get_cuda_device_count() call
FAIL_ON = set()     # devices whose model construction raises


class FakeModel:
    def __init__(self, src, device, compute_type, download_root):
        if device in FAIL_ON:
            raise RuntimeError(f"{device} unavailable")
        LOADS.append((src, device, compute_type))
        self.device, self.compute_type = device, compute_type

    def transcribe(self, path, **kw):
        w = types.SimpleNamespace(word=" Привет", start=0.0, end=0.5, probability=0.99)
        seg = types.SimpleNamespace(text=" Привет", words=[w])
        return iter([seg]), types.SimpleNamespace(language="ru", language_probability=0.98)


def _cuda_count():
    CUDA_PROBES.append(1)
    return 1


sys.modules["faster_whisper"] = types.SimpleNamespace(WhisperModel=FakeModel)
sys.modules["ctranslate2"] = types.SimpleNamespace(get_cuda_device_count=_cuda_count)

import importlib.util
spec = importlib.util.spec_from_file_location("vref_nodes_dev", os.path.join(os.path.dirname(HERE), "nodes.py"))
nodes = importlib.util.module_from_spec(spec); spec.loader.exec_module(nodes)


def reset():
    LOADS.clear(); CUDA_PROBES.clear(); FAIL_ON.clear(); nodes._MODEL_CACHE.clear()


def test_default_is_cpu_int8_for_the_workflow_value_auto():
    reset()
    # production workflows send device=auto, compute_type=auto
    r = nodes._transcribe("x.wav", "small", "auto", "auto", "Russian", environ={})
    assert (r["whisper_device"], r["compute_type"]) == ("cpu", "int8"), r
    assert (r["whisper_device_requested"], r["whisper_device_source"]) == ("cpu", "default")
    assert LOADS == [("small", "cpu", "int8")], LOADS
    assert CUDA_PROBES == [], "the CPU path must not touch CUDA"
    assert r["asr_transcript"] == "Привет" and r["words"][0]["w"] == " Привет"


def test_env_overrides_the_node_input():
    reset()
    r = nodes._transcribe("x.wav", "small", "cuda", "auto", "ru", environ={"ANIMASTOR_WHISPER_DEVICE": "cpu"})
    assert (r["whisper_device"], r["compute_type"], r["whisper_device_source"]) == ("cpu", "int8", "env")
    reset()
    r = nodes._transcribe("x.wav", "small", "auto", "auto", "ru", environ={"ANIMASTOR_WHISPER_DEVICE": " CUDA "})
    assert (r["whisper_device"], r["compute_type"], r["whisper_device_source"]) == ("cuda", "float16", "env")


def test_env_auto_tries_cuda_then_cpu_and_records_the_fallback():
    reset()
    FAIL_ON.add("cuda")
    r = nodes._transcribe("x.wav", "small", "auto", "auto", "ru", environ={"ANIMASTOR_WHISPER_DEVICE": "auto"})
    assert (r["whisper_device"], r["compute_type"], r["whisper_device_requested"]) == ("cpu", "int8", "auto")
    assert len(r["fallback_errors"]) == 1 and r["fallback_errors"][0].startswith("cuda/float16")


def test_invalid_env_is_ignored_explicit_node_input_kept():
    reset()
    r = nodes._transcribe("x.wav", "small", "cuda", "auto", "ru", environ={"ANIMASTOR_WHISPER_DEVICE": "gpu"})
    assert (r["whisper_device"], r["whisper_device_source"]) == ("cuda", "node_input")


def test_cpu_never_gets_float16():
    assert nodes._device_plan("cpu", "float16") == [("cpu", "int8")]
    assert nodes._device_plan("cpu", "int8_float16") == [("cpu", "int8_float16")]
    assert nodes._device_plan("cuda", "int8_float16") == [("cuda", "int8_float16")]
    assert nodes._device_plan("auto", "auto", cuda_ok=False) == [("cpu", "int8")]


def test_model_is_cached_between_jobs():
    reset()
    for _ in range(3):
        nodes._transcribe("x.wav", "small", "auto", "auto", "ru", environ={})
    assert LOADS == [("small", "cpu", "int8")], LOADS
    nodes._transcribe("x.wav", "medium", "auto", "auto", "ru", environ={})
    assert len(LOADS) == 2


def test_node_inputs_keep_the_workflow_values_valid():
    req = nodes.SaveAudioAnimastorReference.INPUT_TYPES()["required"]
    assert "auto" in req["device"][0] and req["device"][1]["default"] == "auto"
    assert "auto" in req["compute_type"][0]
    assert nodes.NODE_VERSION == "1.1.0"


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f(); print("ok", k)
