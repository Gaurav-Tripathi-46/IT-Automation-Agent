# app.py
import os
from fastapi import FastAPI, Request
from botbuilder.core import BotFrameworkAdapter, BotFrameworkAdapterSettings, TurnContext, UserState, MemoryStorage
from botbuilder.schema import Activity, Attachment
from dotenv import load_dotenv
import asyncio

from bot.agentic_bot import AgenticBot
from bot.db import get_software_list, log_request, get_or_create_user
from bot.tools import install_request

load_dotenv()
app = FastAPI()

# Bot Adapter
APP_ID = os.getenv("MICROSOFT_APP_ID", "")
APP_PASSWORD = os.getenv("MICROSOFT_APP_PASSWORD", "")
adapter_settings = BotFrameworkAdapterSettings(APP_ID, APP_PASSWORD)
adapter = BotFrameworkAdapter(adapter_settings)

# Configure state
MEMORY = MemoryStorage()
USER_STATE = UserState(MEMORY)
USER_ID_PROPERTY = USER_STATE.create_property("user_id")

# Agent (LangGraph + Groq)
BOT = AgenticBot()  # uses GROQ_API_KEY

# Preload software list for card submissions
SOFTWARE_LIST = get_software_list()

def get_winget_id(software_name: str):
    for s in SOFTWARE_LIST:
        if s["name"] == software_name:
            return s["winget_id"]
    return None

def build_adaptive_card(softwares):
    actions = [{"type": "Action.Submit", "title": s["name"], "data": {"software": s["name"]}} for s in softwares]
    return {
        "type": "AdaptiveCard",
        "body": [{"type": "TextBlock", "text": "Select software to install:", "weight": "Bolder"}],
        "actions": actions,
        "version": "1.4"
    }

# ---- Handlers ----
async def on_message(turn_context: TurnContext):
    user_id = await USER_ID_PROPERTY.get(turn_context, lambda: None) # Use await here

    if not user_id:
        user_name = turn_context.activity.text
        if user_name:
            # get_or_create_user is not async, so call it directly
            user_id_from_db = get_or_create_user(user_name)
            if user_id_from_db:
                await USER_ID_PROPERTY.set(turn_context, user_id_from_db) # Use await here
                await turn_context.send_activity(f"Thank you, {user_name}! How can I help you today?")
                await USER_STATE.save_changes(turn_context) # Save state
                return  # Skip further processing for this turn
            else:
                await turn_context.send_activity("Sorry, I couldn't register your name. Please try again.")
                await USER_STATE.save_changes(turn_context) # Save state
                return
        else:
            await turn_context.send_activity("I didn't catch your name. Please tell me your name.")
            return

    text = turn_context.activity.text or ""
    # user_name is no longer directly used in log_request or BOT.handle_message after user ID refactor
    # user_name = turn_context.activity.from_property.name 

    if turn_context.activity.value:
        data = turn_context.activity.value
        software_name = data.get("software")
        if software_name:
            winget_id = get_winget_id(software_name)
            log_request(user_id=user_id, software_name=software_name, winget_id=winget_id)
            await turn_context.send_activity(f"Install request for {software_name} has been logged.")
        else:
            await turn_context.send_activity("No software selected.")
        return

    result = await BOT.handle_message(text, user_id) # Pass user_id to bot

    if isinstance(result, dict) and result.get("type") == "AdaptiveCard":
        attachment = Attachment(
            content_type="application/vnd.microsoft.card.adaptive",
            content=result
        )
        reply = Activity(type="message", attachments=[attachment])
        await turn_context.send_activity(reply)
    else:
        await turn_context.send_activity(result)

    await USER_STATE.save_changes(turn_context) # Save state at the end of every message turn

async def on_conversation_update(turn_context: TurnContext):
    if turn_context.activity.members_added:
        for member in turn_context.activity.members_added:
            if member.id != turn_context.activity.recipient.id:
                await turn_context.send_activity("Hello! I'm your IT assistant. What's your name?")

# ---- Endpoint ----
@app.post("/api/messages")
async def messages(req: Request):
    body = await req.json()
    activity = Activity().deserialize(body)
    auth_header = req.headers.get("Authorization", "")

    if activity.type == "message":
        async def process_activity_with_state(turn_context):
            await USER_STATE.load(turn_context)
            await on_message(turn_context)
            await USER_STATE.save_changes(turn_context)
        await adapter.process_activity(activity, auth_header, process_activity_with_state)
    elif activity.type == "conversationUpdate":
        async def process_activity_with_state(turn_context):
            await USER_STATE.load(turn_context)
            await on_conversation_update(turn_context)
            await USER_STATE.save_changes(turn_context)
        await adapter.process_activity(activity, auth_header, process_activity_with_state)

    return {}

if __name__ == "__main__":
    import uvicorn
    print("🚀 Bot server running at http://127.0.0.1:3978/api/messages")
    uvicorn.run("app:app", host="127.0.0.1", port=3978, reload=True)
