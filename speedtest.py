import os, time
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()
c = OpenAI(
    api_key=os.environ["LLM_API_KEY"],
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
)
prompt = [{"role": "user", "content": "Say hello in one short sentence."}]

tests = [
    ("gemini-flash-latest", {}),
    ("gemini-flash-latest", {"reasoning_effort": "none"}),
    ("gemini-flash-lite-latest", {}),
    ("gemini-3.5-flash-lite", {}),
    ("gemini-2.5-flash-lite", {}),
]

for model, extra in tests:
    label = f"{model} {extra if extra else ''}"
    t = time.time()
    try:
        r = c.chat.completions.create(model=model, messages=prompt, max_tokens=100, **extra)
        print(f"{round(time.time() - t, 1):>6}s  OK    {label}")
    except Exception as e:
        print(f"{round(time.time() - t, 1):>6}s  FAIL  {label}  {type(e).__name__}: {str(e)[:90]}")