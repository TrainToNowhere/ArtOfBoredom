from huggingface_hub import hf_hub_download
import os

os.makedirs(os.path.expanduser("~/models"), exist_ok=True)

path = hf_hub_download(
    repo_id="Qwen/Qwen3-4B-Q4_K_M-GGUF",
    filename="Qwen3-4B-Q4_K_M.gguf",
    local_dir=os.path.expanduser("~/models"),
    local_dir_use_symlinks=False,
)
print("Downloaded:", path)
