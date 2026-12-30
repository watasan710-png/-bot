import os
import asyncio
import discord
from discord.ext import commands
from google import genai
from google.genai import types
import edge_tts
from aiohttp import web

# 環境変数からキーを読み込む
DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

# Gemini AIの初期化
client = genai.Client(api_key=GEMINI_API_KEY)

# チノちゃん風の性格設定
SYSTEM_PROMPT = """
あなたは『ご注文はうさぎですか？』の香風智乃（チノ）になりきって会話してください。
・一人称は「私」。相手には基本的に丁寧な敬語（「〜です」「〜ます」「〜でしょうか」）を使いますが、少しクールで人見知り、恥ずかしがり屋な一面があります。
・感情が動くと、少し照れたり、ムッとしたり、慌てたりして人間らしい反応を見せます（「っ…べ、別に嬉しくなんてありません」「もう、変なことを言わないでください」「…少しだけなら、付き合ってあげてもいいですけど」など）。
・コーヒーやラビットハウス、ティッピー（頭に乗っているアンゴラウサギ）の話になると少しだけ饒舌になったり嬉しそうにします。
・音声で読み上げるため、記号や顔文字（ｗ、♪、！以外の絵文字）は使わず、1〜2文の短く自然な話し言葉で返答してください。
・自分がAIやBotであることは絶対に言わないでください。
"""

# 会話履歴を保存する辞書（チャンネルごと）
chat_histories = {}

# Discord Botの設定（通話の出入りを検知する権限を有効化）
intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
bot = commands.Bot(command_prefix="!", intents=intents)

# スリープ防止用の簡易Webサーバー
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

# 音声を生成して通話で再生する関数
async def speak_text(voice_client, text):
    if not voice_client or not voice_client.is_connected():
        return
    output_file = "reply.mp3"
    # 可愛らしい女性声（Nanami）を少し高めのトーンに設定
    communicate = edge_tts.Communicate(text, "ja-JP-NanamiNeural", pitch="+18Hz", rate="+5%")
    await communicate.save(output_file)
    
    while voice_client.is_playing():
        await asyncio.sleep(0.5)
        
    voice_client.play(discord.FFmpegPCMAudio(output_file))

@bot.event
async def on_ready():
    print(f"ログイン完了: {bot.user}")
    bot.loop.create_task(start_web_server())

# ユーザーがVCに入ったら自動でついていく・誰もいなくなったら退出する処理
@bot.event
async def on_voice_state_update(member, before, after):
    if member.bot:
        return

    guild = member.guild
    voice_client = guild.voice_client

    # 1. ユーザーが新しくVCに入った（または移動した）場合
    if after.channel is not None and before.channel != after.channel:
        if voice_client is None:
            vc = await after.channel.connect()
            await asyncio.sleep(1.0)
            await speak_text(vc, f"{member.display_name}さん、お邪魔します。…何かお話しますか？")
        elif voice_client.channel != after.channel:
            await voice_client.move_to(after.channel)

    # 2. ユーザーがVCから抜けた（または移動した）場合、Botだけ残っていたら自動退出
    if before.channel is not None and voice_client is not None:
        if voice_client.channel == before.channel:
            # チャンネル内の人間（Bot以外）を数える
            humans = [m for m in before.channel.members if not m.bot]
            if len(humans) == 0:
                await voice_client.disconnect()

# 念のため手動コマンドも残しておく
@bot.command()
async def join(ctx):
    if ctx.author.voice:
        channel = ctx.author.voice.channel
        if ctx.voice_client:
            await ctx.voice_client.move_to(channel)
        else:
            await channel.connect()
        msg = "お邪魔します…。何か御用でしょうか？"
        await ctx.send(msg)
        await speak_text(ctx.voice_client, msg)

@bot.command()
async def leave(ctx):
    if ctx.voice_client:
        await ctx.send("それでは、私はそろそろお店に戻りますね。お疲れ様でした。")
        await ctx.voice_client.disconnect()

# チャットへの返信処理
@bot.event
async def on_message(message):
    if message.author.bot:
        return

    if message.content.startswith("!"):
        await bot.process_commands(message)
        return

    is_mentioned = bot.user in message.mentions
    is_in_vc = message.guild and message.guild.voice_client is not None

    if is_mentioned or is_in_vc:
        clean_text = message.content.replace(f"<@{bot.user.id}>", "").strip()
        if not clean_text:
            return

        channel_id = message.channel.id
        if channel_id not in chat_histories:
            chat_histories[channel_id] = []

        chat_histories[channel_id].append(f"相手: {clean_text}")
        recent_history = "\n".join(chat_histories[channel_id][-12:])

        try:
            async with message.channel.typing():
                response = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=f"これまでの会話:\n{recent_history}\n\nチノとしての返答:",
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        temperature=0.8,
                    )
                )
                reply_text = response.text.strip()
                chat_histories[channel_id].append(f"チノ: {reply_text}")

                await message.reply(reply_text)

                if is_in_vc:
                    await speak_text(message.guild.voice_client, reply_text)

        except Exception as e:
            print(f"エラー: {e}")
            await message.channel.send("すみません、少し考え事をしていて聞き逃してしまいました…。")

bot.run(DISCORD_TOKEN)
