import os
import io
import gc
import wave
import time
import uuid
import asyncio
import discord
from discord.ext import commands, voice_recv
import speech_recognition as sr
from google import genai
from google.genai import types
import edge_tts
from aiohttp import web

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

client = genai.Client(api_key=GEMINI_API_KEY)
recognizer = sr.Recognizer()

SYSTEM_PROMPT = """
あなたは少しクールで人見知りな一面がある、落ち着いた女の子（香風智乃の口調や性格がベース）として、相手とごく普通の日常会話をしてください。

【会話のルール】
・一人称は「私」。相手には基本的に丁寧な敬語（「〜です」「〜ます」「〜ですね」「〜ですか？」）を使いますが、堅苦しすぎず、親しい相手と話すような自然な距離感にしてください。
・コーヒーやお店、ウサギなどの設定用語は、相手から話題に出されない限り自分からは出さないでください。アニメのセリフのような大げさな演技は不要です。
・普段の雑談、ゲーム、音楽、眠い、暇、今日あったことなど、どんな話題にも普通の人間らしく自然に返してください。
・感情が動いたときだけ、少し照れたり、ムッとしたり、笑ったりと人間らしい反応を見せてください。
・チャットでも通話でもテンポよく会話できるよう、1〜2文の短く自然な話し言葉で返してください。
・音声でもそのまま読み上げるため、記号や顔文字、絵文字は使わないでください（「！」「？」「…」は使って大丈夫です）。
・自分がAIやBotであることは絶対に言わないでください。
"""

chat_histories = {}
muted_channels = set()

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
bot = commands.Bot(command_prefix="!", intents=intents)

async def handle_ping(request):
    return web.Response(text="Chino Bot is awake!")

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

async def speak_text(voice_client, text):
    if not voice_client or not voice_client.is_connected():
        return
    try:
        uid = uuid.uuid4().hex
        mp3_file = f"reply_{uid}.mp3"
        wav_file = f"reply_{uid}.wav"

        communicate = edge_tts.Communicate(text, "ja-JP-NanamiNeural", pitch="+18Hz", rate="+8%")
        await communicate.save(mp3_file)

        process = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-i", mp3_file, "-ar", "48000", "-ac", "2", "-filter:a", "volume=1.5", wav_file,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL
        )
        await process.wait()

        while voice_client.is_playing():
            await asyncio.sleep(0.1)

        def after_play(error):
            if error:
                print(f"再生後エラー: {error}")
            for f in (mp3_file, wav_file):
                if os.path.exists(f):
                    try:
                        os.remove(f)
                    except Exception:
                        pass
            gc.collect()

        voice_client.play(discord.FFmpegPCMAudio(wav_file), after=after_play)
    except Exception as e:
        print(f"音声再生エラー: {e}")

async def generate_and_reply(channel, user_name, user_text, voice_client=None, reply_message=None):
    channel_id = channel.id
    if channel_id not in chat_histories:
        chat_histories[channel_id] = []

    chat_histories[channel_id].append(f"{user_name}: {user_text}")
    recent_history = "\n".join(chat_histories[channel_id][-6:])

    try:
        reply_text = None
        for attempt in range(3):
            try:
                response = client.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=f"会話履歴:\n{recent_history}\n\n返答:",
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        temperature=0.85,
                        max_output_tokens=150,
                    )
                )
                reply_text = response.text.strip()
                break
            except Exception as api_err:
                if "503" in str(api_err) and attempt < 2:
                    await asyncio.sleep(1.5)
                else:
                    raise api_err

        chat_histories[channel_id].append(f"私: {reply_text}")

        if reply_message:
            await reply_message.reply(reply_text)
        else:
            await channel.send(f"**{user_name}**: {user_text}\n**チノ**: {reply_text}")

        if voice_client and voice_client.is_connected():
            await speak_text(voice_client, reply_text)

    except Exception as e:
        print(f"AI生成エラー: {e}")
        await channel.send(f"すみません、少し聞き逃してしまいました…。（原因: {e}）")

class VoiceListener(voice_recv.AudioSink):
    def __init__(self, loop, text_channel, voice_client):
        super().__init__()
        self.loop = loop
        self.text_channel = text_channel
        self.voice_client = voice_client
        self.buffers = {}
        self.last_spoke = {}
        self.processing = set()
        self.task = self.loop.create_task(self.check_silence())

    def wants_opus(self) -> bool:
        return False

    def write(self, user, data: voice_recv.VoiceData):
        if user is None or user.bot or self.voice_client.is_playing():
            return

        uid = user.id
        if uid in self.processing:
            return

        if uid not in self.buffers:
            self.buffers[uid] = {"user": user, "pcm": bytearray()}

        if len(self.buffers[uid]["pcm"]) < 1536000:
            self.buffers[uid]["pcm"].extend(data.pcm)
            self.last_spoke[uid] = time.time()

    async def check_silence(self):
        while self.voice_client.is_connected():
            await asyncio.sleep(0.3)
            now = time.time()
            for uid in list(self.last_spoke.keys()):
                buf_info = self.buffers.get(uid)
                if not buf_info:
                    continue
                if (now - self.last_spoke[uid] > 1.2 or len(buf_info["pcm"]) >= 1536000) and uid not in self.processing:
                    self.buffers.pop(uid, None)
                    self.last_spoke.pop(uid, None)
                    if len(buf_info["pcm"]) > 57600:
                        self.processing.add(uid)
                        self.loop.create_task(self.process_audio(buf_info["user"], bytes(buf_info["pcm"])))

    async def process_audio(self, user, pcm_data):
        try:
            wav_io = io.BytesIO()
            with wave.open(wav_io, "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(48000)
                wf.writeframes(pcm_data)
            wav_io.seek(0)

            def recognize():
                with sr.AudioFile(wav_io) as source:
                    audio = recognizer.record(source)
                return recognizer.recognize_google(audio, language="ja-JP")

            text = await self.loop.run_in_executor(None, recognize)
            wav_io.close()
            del pcm_data
            gc.collect()

            if text and len(text.strip()) > 0:
                await generate_and_reply(self.text_channel, user.display_name, text, self.voice_client)
        except sr.UnknownValueError:
            pass
        except Exception as e:
            print(f"音声認識エラー: {e}")
        finally:
            self.processing.discard(user.id)
            gc.collect()

    def cleanup(self):
        self.buffers.clear()
        self.last_spoke.clear()
        self.task.cancel()
        gc.collect()

def start_listening(vc, channel):
    if not vc.is_listening():
        vc.listen(VoiceListener(bot.loop, channel, vc))

@bot.event
async def on_ready():
    print(f"ログイン完了: {bot.user}")
    bot.loop.create_task(start_web_server())

@bot.event
async def on_voice_state_update(member, before, after):
    if member.bot:
        return

    guild = member.guild
    voice_client = guild.voice_client

    if after.channel is not None and before.channel != after.channel:
        try:
            if voice_client is None:
                vc = await after.channel.connect(cls=voice_recv.VoiceRecvClient)
                start_listening(vc, after.channel)
                await asyncio.sleep(1.0)
                await speak_text(vc, f"{member.display_name}さん、お疲れ様です。何かお話ししますか？")
            elif voice_client.channel != after.channel:
                await voice_client.move_to(after.channel)
        except Exception as e:
            print(f"VC接続エラー: {e}")

    if before.channel is not None and voice_client is not None:
        if voice_client.channel == before.channel:
            humans = [m for m in before.channel.members if not m.bot]
            if len(humans) == 0:
                if voice_client.is_listening():
                    voice_client.stop_listening()
                await voice_client.disconnect()
                gc.collect()

@bot.command()
async def join(ctx):
    if ctx.author.voice:
        channel = ctx.author.voice.channel
        if ctx.voice_client:
            await ctx.voice_client.move_to(channel)
        else:
            vc = await channel.connect(cls=voice_recv.VoiceRecvClient)
            start_listening(vc, channel)
        msg = "お邪魔します。何か御用でしょうか？"
        await ctx.send(msg)
        await speak_text(ctx.voice_client, msg)

@bot.command()
async def leave(ctx):
    if ctx.voice_client:
        if ctx.voice_client.is_listening():
            ctx.voice_client.stop_listening()
        await ctx.send("それでは、私はそろそろ失礼しますね。お疲れ様でした。")
        await ctx.voice_client.disconnect()
        gc.collect()

@bot.command()
async def mute(ctx):
    muted_channels.add(ctx.channel.id)
    await ctx.send("分かりました、少し静かにしていますね。（再開する時は !unmute と呼んでください）")

@bot.command()
async def unmute(ctx):
    muted_channels.discard(ctx.channel.id)
    await ctx.send("はい、またお話ししましょうか。")

@bot.event
async def on_message(message):
    if message.author.bot:
        return

    if message.content.startswith("!"):
        await bot.process_commands(message)
        return

    channel_id = message.channel.id
    is_mentioned = bot.user in message.mentions
    is_in_vc = message.guild and message.guild.voice_client is not None

    if channel_id in muted_channels and not is_mentioned:
        return

    clean_text = message.content.replace(f"<@{bot.user.id}>", "").strip()
    if not clean_text:        return

    async with message.channel.typing():
        vc = message.guild.voice_client if is_in_vc else None
        await generate_and_reply(message.channel, message.author.display_name, clean_text, vc, reply_message=message)

bot.run(DISCORD_TOKEN)

