import urllib.request
import json
import time


def main():
    print('=== 1. Backend /status ===')
    t0 = time.time()
    try:
        with urllib.request.urlopen('http://127.0.0.1:8000/status', timeout=5) as res:
            data = json.loads(res.read().decode())
            print(f'Status 200 in {(time.time()-t0)*1000:.1f}ms')
            print(json.dumps(data, indent=2))
    except Exception as e:
        print(f'Failed: {e}')

    print('\n=== 2. Ollama /api/tags ===')
    t0 = time.time()
    try:
        with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=5) as res:
            tags = json.loads(res.read().decode())
            print(f'Tags 200 in {(time.time()-t0)*1000:.1f}ms')
            for m in tags.get('models', []):
                print(f" - {m.get('name')}: {m.get('size', 0) / 1e9:.2f} GB")
    except Exception as e:
        print(f'Failed: {e}')

    print('\n=== 3. Ollama /api/chat with llama3.1:8b ===')
    t0 = time.time()
    req_data = json.dumps({
        'model': 'llama3.1:8b',
        'messages': [{'role': 'user', 'content': 'Respond with exactly: Hello Sir'}],
        'stream': False
    }).encode('utf-8')
    req = urllib.request.Request('http://127.0.0.1:11434/api/chat', data=req_data, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            chat = json.loads(res.read().decode())
            print(f'Chat 200 in {(time.time()-t0)*1000:.1f}ms')
            print('Message:', chat.get('message', {}).get('content'))
    except Exception as e:
        print(f'Failed: {e}')


if __name__ == "__main__":
    main()
