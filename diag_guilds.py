"""Ask Discord's REST API directly which guilds the bot is a member of."""
import sys
import httpx
import bot as botmod

token = botmod.resolve_token(botmod.load_bot_config())
r = httpx.get("https://discord.com/api/v10/users/@me/guilds",
              headers={"Authorization": f"Bot {token}"}, timeout=20)
print("HTTP", r.status_code)
if r.status_code == 200:
    guilds = r.json()
    print(f"Bot is a MEMBER of {len(guilds)} guild(s):")
    for g in guilds:
        print(f"  - {g['name']} (id {g['id']})")
    if not guilds:
        print("  -> The bot was NOT added to any server as a member.")
else:
    print(r.text[:500])
    sys.exit(1)
