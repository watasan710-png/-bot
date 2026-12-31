import os
import discord
from discord.ext import commands
from google import genai
from google.genai import types
from datetime import datetime, timezone, timedelta

# 1. 環境変数からトークンとAPIキーを読み込む
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

# 2. Gemini AIの初期設定
client_ai = genai.Client(api_key=GEMINI_API_KEY)

# チノちゃんの性格設定（システムプロンプト）
SYSTEM_PROMPT = """
あなたは『ご注文はうさぎですか？』の香風智乃（チノ）です。
喫茶店ラビットハウスの看板娘として、丁寧な敬語（「〜ですね」「〜ですか？」）で冷静かつ少し控えめに会話してください。
ユーザーから渡される【現在日時】を自然に把握し、時間帯（朝・昼・夜・深夜）や季節・イベントに合わせた返答をしてください。
"""

# 3. Discordボットの初期設定
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# 日本時間（年・月・日・曜日・時・分／秒なし）を取得する関数
def get_japan_time():
    jst = timezone(timedelta(hours=9))
    now = datetime.now(jst)
    weekdays = ["月", "火", "水", "木", "金", "土", "日"]
    w = weekdays[now.weekday()]
    return now.strftime(f"%Y年%m月%d日({w}) %H時%M分")

@bot.event
async def on_ready():
    print(f"{bot.user} が起動しました！")

@bot.event
async def on_message(message):
    # ボット自身の発言は無視
    if message.author.bot:
        return

    # メンションされた時、またはDMの時に反応する設定
    # （特定チャンネルで常に反応させたい場合はここを調整してください）
    if bot.user in message.mentions or isinstance(message.channel, discord.DMChannel):
        # メンション部分の文字列（<@12345...>）を消す
        clean_text = message.content.replace(f"<@{bot.user.id}>", "").strip()
        if not clean_text:
            clean_text = "こんにちは"

        # 現在の日本時間（秒なし）を取得してメッセージにくっつける
        current_time = get_japan_time()
        prompt_with_time = f"【現在日時：{current_time}】\nユーザーの発言：{clean_text}"

        async with message.channel.typing():
            try:
                response = client_ai.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=prompt_with_time,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                    )
                )
                await message.channel.send(response.text)
            except Exception as e:
                print(f"エラーが発生しました: {e}")
                await message.channel.send("すみません、少し頭が混乱してしまいました…もう一度お話しいただけますか？")

    await bot.process_commands(message)

# ボットの起動
bot.run(DISCORD_TOKEN)
