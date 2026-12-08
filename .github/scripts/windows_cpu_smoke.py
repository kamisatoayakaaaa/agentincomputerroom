"""Record build flags and a real Windows model-generation smoke test."""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
libs = ROOT / 'smoke-libs'
sys.path.insert(0, str(libs))
handles = [os.add_dll_directory(str(path)) for path in
           [libs, libs / 'bin', libs / 'llama_cpp/lib'] + list(libs.glob('*.libs')) if path.is_dir()]
cache = (ROOT / 'out/CMakeCache.txt').read_text()
assert '_USE_STD_VECTOR_ALGORITHMS=0' in cache
for name, value in {'GGML_NATIVE': 'OFF', 'GGML_AVX2': 'ON', 'GGML_AVX512': 'OFF',
                    'GGML_AVX512_VNNI': 'OFF', 'GGML_AVX_VNNI': 'OFF', 'GGML_OPENMP': 'OFF'}.items():
    assert re.search(r'^' + name + r':\w+=' + value + r'$', cache, re.M), (name, value)
from llama_cpp import Llama, llama_cpp
info = llama_cpp.llama_print_system_info().decode(errors='replace')
print(info, flush=True)
model = ROOT / 'smoke-models/Qwen3.5-2B-Q4_K_M.gguf'
llm = Llama(model_path=str(model), n_ctx=512, n_batch=64, n_threads=2, n_gpu_layers=0,
            split_mode=0, main_gpu=-1, offload_kqv=False, op_offload=False, verbose=False)
try:
    prompt = '<|im_start|>user\n法国首都是哪座城市？只回答中文城市名。<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
    result = llm(prompt, max_tokens=16, temperature=0.1, stop=['<|im_end|>'])
    assert result['choices'][0]['text'].strip(), result
finally:
    llm.close()
wheel = next((ROOT / 'out').glob('*.whl'))
report = {'ok': True, 'platform': sys.platform, 'python': sys.version, 'cpu_profile': 'AVX2, no AVX-512, no native tuning',
          'compiler': 'ClangCL, march=haswell',
          'system_info': info, 'model': model.name, 'completion': result['choices'][0]['text'],
          'wheel': wheel.name, 'wheel_sha256': hashlib.sha256(wheel.read_bytes()).hexdigest()}
(ROOT / 'out/windows-smoke.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report), flush=True)
