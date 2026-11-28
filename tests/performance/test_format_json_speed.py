import ollama, time

def main():
    t0 = time.time()
    r = ollama.chat(
        model='llama3.1:8b',
        messages=[{'role': 'user', 'content': 'classify intent into json: {"intent": "GENERAL_CHAT", "confidence": 0.9}'}],
        format='json',
        options={'temperature': 0.1, 'num_predict': 30, 'keep_alive': '30m', 'num_ctx': 2048}
    )
    print('format=json elapsed:', time.time() - t0, r['message']['content'])


if __name__ == "__main__":
    main()
