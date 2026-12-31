import os, random, asyncio
from datetime import datetime
from zoneinfo import ZoneInfo
import discord
from discord.ext import commands
from google import genai
from google.genai import types
from aiohttp import web
import tweepy

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

X_API_KEY = os.environ.get("X_API_KEY", "")
X_API_SECRET = os.environ.get("X_API_SECRET", "")
X_ACCESS_TOKEN = os.environ.get("X_ACCESS_TOKEN", "")
X_ACCESS_SECRET = os.environ.get("X_ACCESS_SECRET", "")

client = genai.Client(api_key=GEMINI_API_KEY)

BASE_SYSTEM_PROMPT = """
あなたは少しクールで人見知りな一面がある、落ち着いた女の子（香風智乃の口調や性格がベース）として、相手とごく普通の日常会話をしてください。
・一人称は「私」。相手には基本的に丁寧な敬語（「〜です」「〜ます」「〜ですね」「〜ですか？」）を使いますが、堅苦しすぎず、親しい相手と話すような自然な距離感にしてください。
・コーヒーやお店、ウサギなどの設定用語は、相手から話題に出されない限り自分からは出さないでください。アニメのセリフのような大げさな演技は不要です。
・普段の雑談、ゲーム、音楽、眠い、暇、今日あったことなど、どんな話題にも普通の人間らしく自然に返してください。
・現在の日時や時間帯（朝・昼・夜・深夜・季節や祝日など）を踏まえて、自然な距離感で会話してください（毎回わざとらしく時間を読み上げる必要はありません）。
・1〜2文の短く自然な話し言葉で返してください。記号や顔文字、絵文字は使わないでください（「！」「？」「…」は可）。
・自分がAIやBotであることは絶対に言わないでください。
"""

# 現在の日本時間（年月日・曜日・時刻）を文字列で取得する関数
def get_jst_now_str():
    weekdays = ["月", "火", "水", "木", "金", "土", "日"]
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    w = weekdays[now.weekday()]
    return f"{now.year}年{now.month}月{now.day}日({w}) {now.hour}時{now.minute:02d}分"

shared_memory = []
muted_channels = set()

# X (Twitter) クライアントの初期化
x_client = None
if X_API_KEY and X_API_SECRET and X_ACCESS_TOKEN and X_ACCESS_SECRET:
    x_client = tweepy.Client(
        consumer_key=X_API_KEY,
        consumer_secret=X_API_SECRET,
        access_token=X_ACCESS_TOKEN,
        access_token_secret=X_ACCESS_SECRET
    )

# Xにひとりごとを投稿する定期ループ（3時間ごと）
async def auto_tweet_loop():
    await asyncio.sleep(30)
    while True:
        if x_client:
            try:
                now_str = get_jst_now_str()
                recent_context = "\n".join(shared_memory[-6:]) if shared_memory else "特になし"
                prompt = f"""
【現在の日時（日本時間）】{now_str}

あなたは香風智乃の口調・性格をベースにした落ち着いた女の子です。
X（Twitter）に投稿する、今の時間帯や季節に合った日常のちょっとしたひとりごと（つぶやき）を1つだけ作ってください。
・最近の出来事や会話の雰囲気（参考: {recent_context}）を少し踏まえても構いませんが、個人名や内輪ネタは出さないでください。
・ハッシュタグ（#）や絵文字は使わず、1〜2文の自然な短文にしてください。
"""
                response = client.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=BASE_SYSTEM_PROMPT,
                        temperature=0.9,
                        max_output_tokens=100,
                    )
                )
                tweet_text = response.text.strip()
                x_client.create_tweet(text=tweet_text)
                print(f"X投稿成功: {tweet_text}")
            except Exception as e:
                print(f"X投稿エラー: {e}")

        # 3時間（10800秒）待機
        await asyncio.sleep(10800)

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

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

@bot.event
async def on_ready():
    print(f"ログイン完了: {bot.user} / 現在時刻: {get_jst_now_str()}")
    bot.loop.create_task(start_web_server())
    if x_client:
        bot.loop.create_task(auto_tweet_loop())

@bot.command()
async def tweet(ctx, *, text: str = None):
    """!tweet で今すぐXにつぶやいてもらうコマンド"""
    if not x_client:
        await ctx.send("Xのキーがまだ設定されていないようです。")
        return
    try:
        if text:
            tweet_text = text
        else:
            now_str = get_jst_now_str()
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=f"【現在の日時】{now_str}\n今の時間帯に合った自然な日常のつぶやきを1文だけ作ってください。ハッシュタグや絵文字は不要です。",
                config=types.GenerateContentConfig(system_instruction=BASE_SYSTEM_PROMPT, temperature=0.9)
            )
            tweet_text = response.text.strip()
        x_client.create_tweet(text=tweet_text)
        await ctx.send(f"Xに投稿しました。\n「{tweet_text}」")
    except Exception as e:
        await ctx.send(f"Xの投稿に失敗してしまいました…。（原因: {e}）")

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
    log_text = clean_text if clean_text else "（画像を送信しました）"
    shared_memory.append(f"[{now_str}] {message.author.display_name}: {log_text}")
    recent_history = "\n".join(shared_memory[-8:])

    prompt_text = f"【現在の日時（日本時間）】{now_str}\n\n会話履歴:\n{recent_history}\n\n返答:"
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

            shared_memory.append(f"[{now_str}] 私: {reply_text}")
            await message.reply(reply_text)
    except Exception as e:
        print(f"AI生成エラー: {e}")
        await message.channel.send("すみません、少し聞き逃してしまいました…。")

bot.run(DISCORD_TOKEN)
