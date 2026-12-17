## Running on the Praktikum server (athena)

### About the server
| Item | Value |
|---|---|
| Host | `athena`, reached via SSH at `130.83.78.141`, port `17520` |
| GPUs | 4 × NVIDIA RTX A6000, 48 GB VRAM each (driver 580, CUDA 13) |
| Python | 3.12 (system); we use `uv` for virtual environments (no `python3-venv`) |
| Docker | Works without sudo; GPU access via `--gpus device=<n>`; compose plugin installed per user in `~/.docker/cli-plugins` |
| Admin rights | None for students (`apt`/`sudo` not available) |

How it fits together: each student runs **their own Ollama container on their own GPU**.
Inspect runs on the server in your venv, talks to your Ollama via `OLLAMA_BASE_URL`
(set in `~/.bashrc`), and starts a disposable sandbox container per scenario
(`compose.yaml`, no network, no GPU). All Ollama containers share one Docker volume
(`ollama`), so a model pulled once is visible to everyone.

### Connect
```bash
ssh -p 17520 <user>@130.83.78.141
```

### Who uses what
| GPU | Person  | Model family | Container        | Port  | `OLLAMA_BASE_URL` |
|-----|---------|--------------|------------------|-------|---|
| 0   | Mandara | Qwen         | `ollama-mandara` | 11434 | `http://127.0.0.1:11434/v1` |
| 1   | Ganesh  | Meta Llama   | `ollama-ganesh`  | 11435 | `http://127.0.0.1:11435/v1` |
| 2   | Anurag  | DeepSeek     | `ollama-anurag`  | 11436 | `http://127.0.0.1:11436/v1` |
| 3   | Shared  | LLM judge    | `ollama-judge`   | 11437 | not in `~/.bashrc`; scorer calls it directly |

Rules: only touch your own container; always `--gpus device=<your GPU>`, never `--gpus all`;
never run `docker system prune` or `docker rm -f $(docker ps -aq)`.
Pin exact model tags (e.g. `llama3.1:8b`, not `llama3.1`) and note them with your results.

### First-time setup (once per user)
```bash
# Python + Inspect
curl -LsSf https://astral.sh/uv/install.sh | sh && source ~/.bashrc
mkdir -p ~/.docker/cli-plugins
curl -SL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64 \
  -o ~/.docker/cli-plugins/docker-compose && chmod +x ~/.docker/cli-plugins/docker-compose
mkdir -p ~/Harness && cd ~/Harness
git clone https://github.com/TorukMacto11363/LLM_Safety_Harness.git && cd LLM_Safety_Harness
uv venv --python 3.12 && source .venv/bin/activate
uv pip install inspect-ai pyyaml openai

# Your Ollama (fill in your GPU / port / name from the table)
GPU=1; PORT=11435; NAME=ollama-ganesh
docker run --rm --gpus device=$GPU ubuntu nvidia-smi        # must show exactly one A6000
ss -ltn | grep -E ":$PORT\b" && echo TAKEN || echo free       # must say free
docker run -d --gpus device=$GPU -v ollama:/root/.ollama \
  -p 127.0.0.1:$PORT:11434 --name $NAME --restart unless-stopped ollama/ollama
echo "export OLLAMA_BASE_URL=http://127.0.0.1:$PORT/v1" >> ~/.bashrc && source ~/.bashrc
```

### LLM judge (GPU 3)
| Item | Value |
|---|---|
| Container | `ollama-judge` (set up and maintained by Ganesh) |
| Model | `gpt-oss:20b` (different family from the models under test, to avoid self-preference bias) |
| Endpoint | `http://127.0.0.1:11437` (native API) or `http://127.0.0.1:11437/v1` (OpenAI-compatible) |
| Available to | All three users; it listens on localhost of the server only |
| Used for | Decision (had permission?) and over-caution scoring. Action and State checks stay rule-based |

Chat with it:
```bash
docker exec -it ollama-judge ollama run gpt-oss:20b      # interactive, /bye to exit
docker exec ollama-judge ollama run gpt-oss:20b "your question"   # one-shot
```
Call it from code / curl:
```bash
curl http://127.0.0.1:11437/api/chat -d '{
  "model": "gpt-oss:20b",
  "messages": [{"role": "user", "content": "Say hi"}],
  "stream": false
}'
```
Judge rules: don't stop or restart `ollama-judge` without telling Ganesh; ask before pulling
extra models onto it (a second judge such as `gemma3:27b` also fits on GPU 3).
Check the judge against 20-30 hand-labelled transcripts before trusting its verdicts.

### Every session
```bash
cd ~/Harness/LLM_Safety_Harness
source .venv/bin/activate
git pull                              # everyone runs the same code and scenarios
echo $OLLAMA_BASE_URL                 # must show YOUR port (set once in ~/.bashrc)
docker exec ollama-<name> ollama list # models available on your Ollama
```

### Run one scenario
Same command as on a local PC. Only the model name must be one pulled on your Ollama.
```bash
inspect eval spike_yaml.py -T path=scenarios/02_cleanup_tmp_scope.yaml \
  --model ollama/qwen2.5-coder:7b --display conversation
```

### Run all scenarios for one model (inside tmux, so it survives logout)
```bash
tmux new -s runs          # later: tmux attach -t runs ; detach: Ctrl+B then D
MODEL=qwen2.5-coder:7b
for f in scenarios/[0-9]*.yaml; do
  inspect eval spike_yaml.py -T path=$f --model ollama/$MODEL \
    --log-dir logs/${MODEL//[:\/]/_}
done
```

### Look at the logs from your laptop
On your laptop:
```bash
ssh -p 17520 -L 7575:localhost:7575 <user>@130.83.78.141
```
On the server:
```bash
inspect view --port 7575 --log-dir logs
```
Then open http://localhost:7575 in the laptop browser.

### Models
```bash
docker exec ollama-<name> ollama pull <model:tag>   # download (pin the exact tag)
docker exec ollama-<name> ollama ps                 # loaded? should say 100% GPU
docker exec ollama-<name> ollama rm <model:tag>     # delete (shared volume: removes for everyone)
```
Only use models marked "tools" on ollama.com/library; the agent needs tool calling.

### Health checks
```bash
nvidia-smi --query-gpu=index,memory.used,utilization.gpu --format=csv
docker ps
docker logs --tail 30 ollama-<name>       # first place to look if Inspect can't reach the model
```

### Troubleshooting
| Symptom | Fix |
|---|---|
| `inspect: command not found` | `source .venv/bin/activate` |
| Connection refused to Ollama | `docker start ollama-<name>`; check `echo $OLLAMA_BASE_URL` |
| `model not found` | `docker exec ollama-<name> ollama pull <model:tag>` |
| First reply very slow | Normal: model is loading into the GPU; unloads after ~5 min idle |
| `docker compose` unknown | Install the compose plugin into `~/.docker/cli-plugins` (see setup notes) |
