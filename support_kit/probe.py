"""Isolated native smoke test; a crashing DLL cannot kill the installer."""
import json
import os
import struct
import sys
from pathlib import Path


def main():
    root, model = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    libs = root / "libs"
    sys.path.insert(0, str(libs))
    handles = []
    if os.name == "nt":
        handles = [os.add_dll_directory(str(p)) for p in
                   [libs, libs / "native", libs / "bin", libs / "llama_cpp/lib"] + list(libs.glob("*.libs"))
                   if p.is_dir()]
    import numpy
    from llama_cpp import Llama, llama_cpp
    report = {"python": sys.version, "bits": struct.calcsize("P") * 8,
              "numpy": numpy.__version__, "model": model.name,
              "system_info": llama_cpp.llama_print_system_info().decode(errors="replace")}
    llm = Llama(model_path=str(model), n_ctx=512, n_batch=32, n_threads=2,
                n_threads_batch=2, n_gpu_layers=0, split_mode=0, main_gpu=-1,
                offload_kqv=False, op_offload=False, verbose=False)
    try:
        result = llm("Write a Java comment saying hello.\n", max_tokens=4, temperature=0.1)
        report["completion"] = result["choices"][0]["text"]
        if not report["completion"].strip():
            raise RuntimeError("模型未输出文字")
    finally:
        llm.close()
    report["ok"] = True
    print("PROBE_RESULT=" + json.dumps(report, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
