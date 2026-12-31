import os, uuid, asyncio
from datetime import datetime
from zoneinfo import ZoneInfo
import discord
from discord.ext import commands
from google import genai
from google.genai import types
import edge_tts
from aiohttp import web

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
MEMORY_CHANNEL_ID = int(os.environ.get("MEMORY_CHANNEL_ID", "0"))

client = genai.Client(api_key=GEMINI_API_KEY)

BASE_SYSTEM_PROMPT = """
あなたは少しクールで人見知りな一面がある、落ち着いた女の子（香風智乃の口調や性格がベース）として、相手とごく普通の日常会話をしてください。
・一人称は「私」。相手には基本的に丁寧な敬語（「〜です」「〜ます」「〜ですね」「〜ですか？」）を使いますが、堅苦しすぎず、親しい相手と話すような自然な距離感にしてください。
・コーヒーやお店、ウサギなどの設定用語は、相手から話題に出されない限り自分からは出さないでください。アニメのセリフのような大げさな演技は不要です。
・普段の雑談、ゲーム、音楽、眠い、暇、今日あったことなど、どんな話題にも普通の人間らしく自然に返してください。画像が送られたときは、画像の内容を見て自然な感想を言ってください。
・現在の日時や時間帯（朝・昼・夜・深夜・季節や祝日など）、そして【長期記憶メモ】にある相手との過去の思い出や好みを踏まえて、自然な距離感で会話してください（毎回わざとらしく時間を読み上げる必要はありません）。
・1〜2文の短く自然な話し言葉で返してください。記号や顔文字、絵文字は使わないでください（「！」「？」「…」は可）。
・自分がAIやBotであることは絶対に言わないでください。
"""

def get_jst_now_str():
    weekdays = ["月", "火", "水", "木", "金", "土", "日"]
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    w = weekdays[now.weekday()]
    return f"{now.year}年{now.month}月{now.day}日({w}) {now.hour}時{now.minute:02d}分"

muted_channels = set()

intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
intents.members = True
bot = commands.Bot(command_prefix="!", intents=intents)

async def handle_ping(request):
    return web.Response(text=f"Chino Bot is awake! ({get_jst_now_str()})")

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
        voice_client.play(discord.FFmpegPCMAudio(wav_file), after=after_play)
    except Exception as e:
        print(f"音声再生エラー: {e}")

async def load_long_term_memories():
    if not MEMORY_CHANNEL_ID:
        return "（長期記憶チャンネル未設定）"
    ch = bot.get_channel(MEMORY_CHANNEL_ID)
    if not ch:
        try:
            ch = await bot.fetch_channel(MEMORY_CHANNEL_ID)
        except Exception:
            return "（記憶の読み込みに失敗）"
    memories = []
    try:
        async for m in ch.history(limit=100):
            if m.content.strip():
                memories.append(m.content.strip())
        memories.reverse()
    except Exception as e:
        print(f"長期記憶読み込みエラー: {e}")
    return "\n".join(memories) if memories else "（まだ特別な記憶はありません）"

async def extract_and_save_memory(user_name, user_text, bot_reply):
    if not MEMORY_CHANNEL_ID or not user_text:
        return
    ch = bot.get_channel(MEMORY_CHANNEL_ID)
    if not ch:
        return
    try:
        now = datetime.now(ZoneInfo("Asia/Tokyo"))
        date_tag = f"{now.year}/{now.month}/{now.day}"
        check_prompt = f"""
以下の会話から、数年先まで覚えておくべき重要な事実（相手の名前、呼び方、誕生日、好きなもの・嫌いなもの、趣味、仕事・学校、大きな出来事、約束など）があれば、1行の短い箇条書きメモにまとめてください。
単なる挨拶や雑談だけで、長期的に覚える必要がない場合は「NONE」とだけ出力してください。

相手({user_name}): {user_text}
チノ: {bot_reply}
"""
        res = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=check_prompt,
            config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=80)
        )
        memo = res.text.strip()
        if memo and "NONE" not in memo.upper():
            await ch.send(f"[{date_tag}] {memo}")
            print(f"長期記憶を保存しました: [{date_tag}] {memo}")
    except Exception as e:
        print(f"長期記憶保存エラー: {e}")

@bot.event
async def on_ready():
    print(f"ログイン完了: {bot.user} / 現在時刻: {get_jst_now_str()}")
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
                vc = await after.channel.connect()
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
                await voice_client.disconnect()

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

@bot.command()
async def leave(ctx):
    if ctx.voice_client:
        await ctx.send("それでは、私はそろそろ失礼しますね。お疲れ様でした。")
        await ctx.voice_client.disconnect()

@bot.command()
async def remember(ctx, *, memo: str):
    if not MEMORY_CHANNEL_ID:
        await ctx.send("記憶用のチャンネルIDが設定されていないようです。")
        return
    ch = bot.get_channel(MEMORY_CHANNEL_ID)
    if ch:
        now = datetime.now(ZoneInfo("Asia/Tokyo"))
        await ch.send(f"[{now.year}/{now.month}/{now.day}] {memo}")
        await ctx.send(f"はい、しっかり覚えておきますね。（「{memo}」を記憶しました）")

@bot.command()
async def memories(ctx):
    mem_text = await load_long_term_memories()
    await ctx.send(f"私が覚えている大切なことは、こちらです。\n```\n{mem_text[:1800]}\n```")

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
    if MEMORY_CHANNEL_ID and message.channel.id == MEMORY_CHANNEL_ID:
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
    image_parts = []
    for att in message.attachments:
        if att.content_type and att.content_type.startswith("image/"):
            try:
                img_bytes = await att.read()
                image_parts.append(types.Part.from_bytes(data=img_bytes, mime_type=att.content_type))
            except Exception as img_err:
                print(f"画像読み込みエラー: {img_err}")

    if not clean_text and not image_parts:
        return

    now_str = get_jst_now_str()
    long_term_mem = await load_long_term_memories()

    history_lines = []
    try:
        past_msgs = [msg async for msg in message.channel.history(limit=10)]
        past_msgs.reverse()
        for m in past_msgs:
            if m.content.startswith("!"):
                continue
            speaker = "私" if m.author == bot.user else m.author.display_name
            txt = m.content.replace(f"<@{bot.user.id}>", "").strip()
            if not txt and m.attachments:
                txt = "（画像を送信しました）"
            if txt:
                history_lines.append(f"{speaker}: {txt}")
    except Exception as hist_err:
        print(f"履歴取得エラー: {hist_err}")

    recent_history = "\n".join(history_lines)

    prompt_text = f"""【現在の日時（日本時間）】{now_str}

【長期記憶メモ（過去の大切な思い出・相手の情報）】
{long_term_mem}

【直近の会話履歴】
{recent_history}

返答:"""
    contents = [prompt_text] + image_parts if image_parts else prompt_text

    try:
        async with message.channel.typing():
            reply_text = None
            for attempt in range(3):
                try:
                    response = client.models.generate_content(
                        model="gemini-3.5-flash-lite",
                        contents=contents,
                        config=types.GenerateContentConfig(
                            system_instruction=BASE_SYSTEM_PROMPT,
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

            await message.reply(reply_text)
            if is_in_vc:
                await speak_text(message.guild.voice_client, reply_text)

