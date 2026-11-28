"""
Benchmarks num_ctx: 2048 vs num_ctx: 4096 on local RTX 4050 Ollama inference.
Measures VRAM usage, TTFT, generation speed, temperature, and multi-turn context retention.
"""
import time
import json
import subprocess
import requests
import ollama
from config import TEXT_MODEL

def get_gpu_metrics():
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total,temperature.gpu,utilization.gpu", "--format=csv,noheader,nounits"],
            text=True
        )
        used, total, temp, util = [float(x.strip()) for x in out.strip().split(",")]
        return {"vram_used_mb": used, "vram_total_mb": total, "temp_c": temp, "gpu_util": util}
    except Exception as e:
        return {"error": str(e)}


def main():
    print("=" * 60)
    print("TESTING CONTEXT WINDOW CONFIGURATION: 2048 vs 4096 TOKENS")
    print("=" * 60)

    # Simulate a 10-turn conversation with code snippets (~1,200 tokens of history)
    long_history = [
        {"role": "user", "content": "I am working on a FastAPI microservice in Python. It handles user authentication using JWT and bcrypt."},
        {"role": "assistant", "content": "Understood, Sir. A FastAPI service with JWT and bcrypt is standard and clean. Let us ensure the secret key is loaded from the environment and token expiration is strictly enforced."},
        {"role": "user", "content": "Here is my token creation function:\n```python\ndef create_access_token(data: dict, expires_delta: timedelta = None):\n    to_encode = data.copy()\n    expire = datetime.utcnow() + (expires_delta or timedelta(minutes=15))\n    to_encode.update({'exp': expire})\n    return jwt.encode(to_encode, SECRET_KEY, algorithm='HS256')\n```\nDoes this look secure?"},
        {"role": "assistant", "content": "Sir, your implementation is generally sound, but datetime.utcnow() is deprecated in newer Python versions; datetime.now(timezone.utc) is preferred to avoid timezone confusion."},
        {"role": "user", "content": "What about password hashing? I have:\n```python\ndef hash_password(password: str) -> str:\n    return pwd_context.hash(password)\n```"},
        {"role": "assistant", "content": "Passing passlib with bcrypt or argon2 is reliable, Sir. Ensure your work factor / rounds are tuned appropriately."},
        {"role": "user", "content": "Now I want to add a health check endpoint and verify my previous questions about JWT and bcrypt. Can you summarize our session so far and provide the health check code?"}
    ]

    contexts_to_test = [2048, 4096]
    bench_results = {}

    for ctx in contexts_to_test:
        print(f"\n--- Testing num_ctx = {ctx} ---")
        gpu_before = get_gpu_metrics()
        print(f"  VRAM before: {gpu_before.get('vram_used_mb')} MiB | Temp: {gpu_before.get('temp_c')} C")

        t0 = time.time()
        stream = ollama.chat(
            model=TEXT_MODEL,
            messages=long_history,
            options={
                "temperature": 0.7,
                "num_predict": 300,
                "num_ctx": ctx,
            },
            keep_alive="30m",
            stream=True,
        )
        first_token_time = None
        chunks = []
        for chunk in stream:
            if first_token_time is None:
                first_token_time = time.time() - t0
            chunks.append(chunk["message"]["content"])
        total_time = time.time() - t0
        gpu_after = get_gpu_metrics()
        full_response = "".join(chunks).strip()

        tok_count = len(chunks)
        gen_time = total_time - (first_token_time or 0)
        tok_per_sec = round(tok_count / (gen_time + 1e-5), 1)

        bench_results[ctx] = {
            "ttft_s": round(first_token_time or 0, 3),
            "total_time_s": round(total_time, 3),
            "tokens": tok_count,
            "tok_per_sec": tok_per_sec,
            "vram_used_mb": gpu_after.get("vram_used_mb"),
            "temp_c": gpu_after.get("temp_c"),
            "response_sample": full_response[:120],
            "retains_jwt_and_bcrypt": ("jwt" in full_response.lower() and "bcrypt" in full_response.lower()),
        }

        print(f"  TTFT: {bench_results[ctx]['ttft_s']}s | Total: {bench_results[ctx]['total_time_s']}s | Speed: {tok_per_sec} tok/s")
        print(f"  VRAM after: {gpu_after.get('vram_used_mb')} MiB | Temp: {gpu_after.get('temp_c')} C")
        print(f"  Retained multi-turn context (JWT & bcrypt): {bench_results[ctx]['retains_jwt_and_bcrypt']}")

    with open("context_scaling_results.json", "w") as f:
        json.dump(bench_results, f, indent=2)

    print("\n" + "=" * 60)
    print("CONTEXT SCALING BENCHMARK COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    main()
