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
・【重要】会話には複数の人が参加することがあります。発言者の「名前」と「ユーザーID」をよく見て、一人ひとりを別人として正しく区別し、今話しかけてきた相手に合わせて返答してください。
・現在の日時や時間帯、そして【長期記憶メモ】にあるその人ごとの過去の思い出や好みを踏まえて会話してください。
・1〜2文の短く自然な話し言葉で返してください。記号や顔文字、絵文字は使わないでください（「！」「？」「…」は可）。
・自分がAIやBotであることは絶対に言わないでください。
"""

def get_jst_now_str():
    weekdays = ["月", "火", "水", "木", "金", "土", "日"]
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    return f"{now.year}年{now.month}月{now.day}日({weekdays[now.weekday()]}) {now.hour}時{now.minute:02d}分"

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
    site = web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", 8080)))
    await site.start()

async def speak_text(voice_client, text):
    if not voice_client or not voice_client.is_connected():
        return
    try:
        uid = uuid.uuid4().hex
        mp3_file, wav_file = f"reply_{uid}.mp3", f"reply_{uid}.wav"
        await edge_tts.Communicate(text, "ja-JP-NanamiNeural", pitch="+18Hz", rate="+8%").save(mp3_file)
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-i", mp3_file, "-ar", "48000", "-ac", "2", "-filter:a", "volume=1.5", wav_file,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
        )
        await proc.wait()
        while voice_client.is_playing():
            await asyncio.sleep(0.1)
        def after_play(error):
            for f in (mp3_file, wav_file):
                if os.path.exists(f):
                    try: os.remove(f)
                    except Exception: pass
        voice_client.play(discord.FFmpegPCMAudio(wav_file), after=after_play)
    except Exception as e:
        print(f"音声再生エラー: {e}")

async def load_long_term_memories():
    if not MEMORY_CHANNEL_ID:
        return "（長期記憶チャンネル未設定）"
    ch = bot.get_channel(MEMORY_CHANNEL_ID) or await bot.fetch_channel(MEMORY_CHANNEL_ID)
    memories = [m.content.strip() async for m in ch.history(limit=100) if m.content.strip()]
    memories.reverse()
    return "\n".join(memories) if memories else "（まだ特別な記憶はありません）"

async def extract_and_save_memory(user_id, user_name, user_text, bot_reply):
    if not MEMORY_CHANNEL_ID or not user_text:
        return
    ch = bot.get_channel(MEMORY_CHANNEL_ID)
    if not ch:
        return
    try:
        now = datetime.now(ZoneInfo("Asia/Tokyo"))
        date_tag = f"{now.year}/{now.month}/{now.day}"
        prompt = f"以下の会話から数年先まで覚えておくべき重要な事実（名前、呼び方、誕生日、好み、趣味、仕事・学校、大きな出来事、約束など）があれば主語を含めて1行の短いメモにまとめてください。不要なら「NONE」とだけ出力してください。\n発言者:{user_name}(ID:{user_id})\n発言:{user_text}\n返答:{bot_reply}"
        res = client.models.generate_content(
            model="gemini-3.5-flash-lite", contents=prompt,
            config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=80)
        )
        memo = res.text.strip()
        if memo and "NONE" not in memo.upper():
            await ch.send(f"[{date_tag}] [{user_name} / ID:{user_id}] {memo}")
    except Exception as e:
        print(f"長期記憶保存エラー: {e}")

@bot.event
async def on_ready():
    print(f"ログイン完了: {bot.user} / {get_jst_now_str()}")
    bot.loop.create_task(start_web_server())

@bot.event
async def on_voice_state_update(member, before, after):
    if member.bot:
        return
    vc = member.guild.voice_client
    if after.channel and before.channel != after.channel:
        try:
            if not vc:
                new_vc = await after.channel.connect()
                await asyncio.sleep(1.0)
                await speak_text(new_vc, f"{member.display_name}さん、お疲れ様です。何かお話ししますか？")
            elif vc.channel != after.channel:
                await vc.move_to(after.channel)
        except Exception as e:
            print(f"VC接続エラー: {e}")
    if before.channel and vc and vc.channel == before.channel:
        if len([m for m in before.channel.members if not m.bot]) == 0:
            await vc.disconnect()

@bot.command()
async def join(ctx):
    if ctx.author.voice:
        ch = ctx.author.voice.channel
        vc = await ctx.voice_client.move_to(ch) if ctx.voice_client else await ch.connect()
        vc = ctx.voice_client
        await ctx.send("お邪魔します。何か御用でしょうか？")
        await speak_text(vc, "お邪魔します。何か御用でしょうか？")

@bot.command()
async def leave(ctx):
    if ctx.voice_client:
        await ctx.send("それでは、私はそろそろ失礼しますね。お疲れ様でした。")
        await ctx.voice_client.disconnect()

@bot.command()
async def remember(ctx, *, memo: str):
    ch = bot.get_channel(MEMORY_CHANNEL_ID) if MEMORY_CHANNEL_ID else None
    if ch:
        now = datetime.now(ZoneInfo("Asia/Tokyo"))
        await ch.send(f"[{now.year}/{now.month}/{now.day}] [{ctx.author.display_name} / ID:{ctx.author.id}] {memo}")
        await ctx.send(f"はい、{ctx.author.display_name}さんのことですね。しっかり覚えておきます。")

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

async def generate_reply_safely(contents):
    for attempt in range(3):
        try:
            res = client.models.generate_content(
                model="gemini-3.5-flash-lite", contents=contents,
                config=types.GenerateContentConfig(system_instruction=BASE_SYSTEM_PROMPT, temperature=0.85, max_output_tokens=150)
            )
            return res.text.strip()
        except Exception as e:
            if "503" in str(e) and attempt < 2: await asyncio.sleep(1.5)
            else: raise e

@bot.event
async def on_message(message):
    if message.author.bot or (MEMORY_CHANNEL_ID and message.channel.id == MEMORY_CHANNEL_ID):
        return
    if message.content.startswith("!"):
        await bot.process_commands(message)
        return
    if message.channel.id in muted_channels and bot.user not in message.mentions:
        return

    clean_text = message.content.replace(f"<@{bot.user.id}>", "").strip()
    image_parts = []
    for att in message.attachments:
        if att.content_type and att.content_type.startswith("image/"):
            try:
                image_parts.append(types.Part.from_bytes(data=await att.read(), mime_type=att.content_type))
            except Exception as e:
                print(f"画像エラー: {e}")
    if not clean_text and not image_parts:
        return

    long_term_mem = await load_long_term_memories()
    history_lines = []
    past_msgs = [msg async for msg in message.channel.history(limit=12)]
    past_msgs.reverse()
    for m in past_msgs:
        if m.content.startswith("!"): continue
        sp = "チノ(私)" if m.author == bot.user else f"{m.author.display_name}(ID:{m.author.id})"
        txt = m.content.replace(f"<@{bot.user.id}>", "").strip() or ("（画像）" if m.attachments else "")
        if txt: history_lines.append(f"{sp}: {txt}")

    speaker = f"{message.author.display_name} (ID:{message.author.id})"
    prompt = f"【現在日時】{get_jst_now_str()}\n【相手】{speaker}\n\n【長期記憶】\n{long_term_mem}\n\n【履歴】\n" + "\n".join(history_lines) + f"\n\n{speaker} への返答:"
    contents = [prompt] + image_parts if image_parts else prompt

    async with message.channel.typing():
        reply_text = await generate_reply_safely(contents)
        if reply_text:
            await message.reply(reply_text)
            if message.guild and message.guild.voice_client:
                await speak_text(message.guild.voice_client, reply_text)
            bot.loop.create_task(extract_and_save_memory(message.author.id, message.author.display_name, clean_text, reply_text))

bot.run(DISCORD_TOKEN)
