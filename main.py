import os, io, gc, time, uuid, asyncio
import discord
from discord.ext import commands
import speech_recognition as sr
from google import genai
from google.genai import types
import edge_tts
from aiohttp import web

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

client = genai.Client(api_key=GEMINI_API_KEY)
recognizer = sr.Recognizer()
recognizer.energy_threshold = 150
recognizer.dynamic_energy_threshold = True

SYSTEM_PROMPT = """
あなたは少しクールで人見知りな一面がある、落ち着いた女の子（香風智乃の口調や性格がベース）として、相手とごく普通の日常会話をしてください。
・一人称は「私」。相手には基本的に丁寧な敬語（「〜です」「〜ます」「〜ですね」「〜ですか？」）を使いますが、堅苦しすぎず、親しい相手と話すような自然な距離感にしてください。
・コーヒーやお店、ウサギなどの設定用語は、相手から話題に出されない限り自分からは出さないでください。アニメのセリフのような大げさな演技は不要です。
・普段の雑談、ゲーム、音楽、眠い、暇、今日あったことなど、どんな話題にも普通の人間らしく自然に返してください。
・感情が動いたときだけ、少し照れたり、ムッとしたり、笑ったりと人間らしい反応を見せてください。
・1〜2文の短く自然な話し言葉で返してください。記号や顔文字、絵文字は使わないでください（「！」「？」「…」は可）。
・自分がAIやBotであることは絶対に言わないでください。
"""

chat_histories = {}
muted_channels = set()
recording_tasks = {}

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
intents.members = True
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
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        await process.wait()
        while voice_client.is_playing():
            await asyncio.sleep(0.1)
        def after_play(error):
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

async def finished_callback(sink: discord.sinks.WaveSink, channel: discord.TextChannel, vc: discord.VoiceClient):
    if not sink.audio_data:
        return
    for user_id, audio in sink.audio_data.items():
        user = bot.get_user(user_id)
        if user and user.bot:
            continue
        user_name = user.display_name if user else "相手"
        audio.file.seek(0)
        wav_bytes = audio.file.read()
        print(f"音声データ受信 ({user_name}): {len(wav_bytes)} bytes")
        if len(wav_bytes) < 10000:
            continue
        def recognize(data):
            try:
                with sr.AudioFile(io.BytesIO(data)) as source:
                    audio_data = recognizer.record(source)
                return recognizer.recognize_google(audio_data, language="ja-JP")
            except sr.UnknownValueError:
                return None
            except Exception as err:
                print(f"音声認識詳細エラー: {err}")
                return None
        text = await bot.loop.run_in_executor(None, recognize, wav_bytes)
        del wav_bytes
        gc.collect()
        if text and len(text.strip()) > 0:
            print(f"聞き取り成功 ({user_name}): {text}")
            await generate_and_reply(channel, user_name, text, vc)

async def listen_loop(vc: discord.VoiceClient, channel: discord.TextChannel):
    await asyncio.sleep(2.0)
    while vc.is_connected():
        if vc.is_playing():
            await asyncio.sleep(0.3)
            continue
        try:
            sink = discord.sinks.WaveSink()
            vc.start_recording(sink, finished_callback, channel, vc)
            await asyncio.sleep(3.5)
            if vc.recording:
                vc.stop_recording()
            await asyncio.sleep(0.3)
        except Exception as e:
            print(f"録音ループエラー: {e}")
            await asyncio.sleep(1.0)
        gc.collect()

def start_vc_listener(guild_id, vc, channel):
    if guild_id in recording_tasks:
        recording_tasks[guild_id].cancel()
    recording_tasks[guild_id] = bot.loop.create_task(listen_loop(vc, channel))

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

    # 1. ユーザーがVCに入った・移動した場合はついていく
    if after.channel is not None and before.channel != after.channel:
        try:
            if voice_client is None:
                vc = await after.channel.connect()
                await asyncio.sleep(1.0)
                await speak_text(vc, f"{member.display_name}さん、お疲れ様です。何かお話ししますか？")
                start_vc_listener(guild.id, vc, after.channel)
            elif voice_client.channel != after.channel:
                await voice_client.move_to(after.channel)
                start_vc_listener(guild.id, voice_client, after.channel)
        except Exception as e:
            print(f"VC接続エラー: {e}")

    # 2. ユーザーがVCから抜けた・移動した場合、人間がいなくなったら即座に切断する
    if before.channel is not None and voice_client is not None:
        if voice_client.channel == before.channel:
            humans = [m for m in before.channel.members if not m.bot]
            if len(humans) == 0:
                print("人がいなくなったためVCを自動退出します")
                if guild.id in recording_tasks:
                    recording_tasks[guild.id].cancel()
                if voice_client.recording:
                    voice_client.stop_recording()
                await voice_client.disconnect()
                gc.collect()

@bot.command()
async def join(ctx):
    if ctx.author.voice:
        channel = ctx.author.voice.channel
        if ctx.voice_client:
            await ctx.voice_client.move_to(channel)
            vc = ctx.voice_client
        else:
            vc = await channel.connect()
        msg = "お邪魔します。何か御用でしょうか？"
        await ctx.send(msg)
        await speak_text(vc, msg)
        start_vc_listener(ctx.guild.id, vc, channel)

@bot.command()
async def leave(ctx):
    if ctx.voice_client:
        if ctx.guild.id in recording_tasks:
            recording_tasks[ctx.guild.id].cancel()
        if ctx.voice_client.recording:
            ctx.voice_client.stop_recording()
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
    if not clean_text:
        return
    async with message.channel.typing():
        vc = message.guild.voice_client if is_in_vc else None
        await generate_and_reply(message.channel, message.author.display_name, clean_text, vc, reply_message=message)

bot.run(DISCORD_TOKEN)
