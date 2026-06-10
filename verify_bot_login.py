"""Connect to Discord once, confirm the token works, print identity + servers, then exit.
Does NOT start the scan loop — purely a login check."""
import asyncio
import sys

import discord

import bot as botmod

token = botmod.resolve_token(botmod.load_bot_config())
if not token:
    print("NO TOKEN"); sys.exit(2)

client = discord.Client(intents=discord.Intents.default())


@client.event
async def on_ready():
    print(f"LOGIN OK: {client.user} (id {client.user.id})")
    guilds = list(client.guilds)
    print(f"SERVERS: {len(guilds)}")
    for g in guilds:
        print(f"  - {g.name} (id {g.id})")
    if not guilds:
        print("  (not in any server yet — needs the invite link)")
    await client.close()


async def main():
    try:
        await asyncio.wait_for(client.start(token), timeout=30)
    except discord.LoginFailure:
        print("LOGIN FAILED: token rejected by Discord")
        sys.exit(1)
    except asyncio.TimeoutError:
        print("TIMEOUT: connected but on_ready didn't fire in 30s")
        sys.exit(1)


asyncio.run(main())
