FROM python:3.11-slim

RUN apt-get update && apt-get install -y ffmpeg && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN pip install --no-cache-dir -U "py-cord[voice]" PyNaCl SpeechRecognition google-genai edge-tts aiohttp

COPY . .
CMD ["python", "main.py"]

