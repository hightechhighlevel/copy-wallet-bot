import os
import logging
import sqlite3
import requests
import asyncio
import nest_asyncio
import json
import websockets
import struct
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes
)
from dotenv import load_dotenv, set_key
from solana.rpc.api import Client
from solana.rpc import types

from solders.message import to_bytes_versioned, Message
from solders.transaction import Transaction, VersionedTransaction
from solders.instruction import Instruction
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.token.associated import get_associated_token_address
from solders.hash import Hash
from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.signature import Signature
from telegram.error import NetworkError, TimedOut
# from solana_utils import confirm_transaction
from spl.token.instructions import create_associated_token_account
import time
from datetime import datetime, timedelta, timezone

import httpx
import base64
import base58
from Client.instructions.buy import buy, BuyArgs, BuyAccounts
from Client.instructions.sell import sell, SellArgs, SellAccounts

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
import datetime

async def send_telegram_message_safe(bot, chat_id, text):
    """Sends a message to Telegram with error handling and retries."""
    for attempt in range(5):  # Retry up to 5 times
        try:
            await send_telegram_message_safe(bot, chat_id, text)
            return  # Success, exit loop
        except (NetworkError, TimedOut, httpx.ReadError) as e:
            print(f"⚠️ Telegram API error: {e}. Retrying ({attempt+1}/5)...")
            await asyncio.sleep(2 ** attempt)  # Exponential backoff (2s, 4s, 8s...)
    print("🚨 Telegram API failed after multiple attempts!")

# Load environment variables
load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
HELIUS_API_KEY = os.getenv("HELIUS_API_KEY")
global PRIVATE_KEY
PRIVATE_KEY = os.getenv("PRIVATE_KEY")
HELIUS_RPC_URL= os.getenv("HELIUS_RPC_URL") # Wallet Private Key (Used for Trading)
HELIUS_WS_URL=os.getenv("HELIUS_WS_URL")
JUPITER_QUOTE_URI = os.getenv("JUPITER_QUOTE_URI")
JUPITER_SWAP_URP = os.getenv("JUPITER_SWAP_URP")
RAY_BASE_HOST = "https://api-v3.raydium.io"
RAY_PRIORITY_FEE_URL = "/main/auto-fee"
RAY_SWAP_HOST = "https://transaction-v1.raydium.io"
BONDING_CURVE_SEED = b"bonding-curve"
PUMP_PROGRAM_ID = Pubkey.from_string("6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P")
TOKEN_PROGRAM_ID = Pubkey.from_string('TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA')
ASSOCIATED_TOKEN_PROGRAM_ID = Pubkey.from_string('ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL')
PUMP_CURVE_STATE_OFFSETS = {
    'VIRTUAL_TOKEN_RESERVES': 0x08,
    'VIRTUAL_SOL_RESERVES': 0x10,
}
SOL_MINT_ADDRESS = "So11111111111111111111111111111111111111112"
SET_COMPUTE_UNIT_LIMIT = 16
SET_COMPUTE_UNIT_PRICE = 2
wallet_balances = {}

# Initialize Solana Client (if needed for other actions)
solana_client = Client(HELIUS_RPC_URL)  # Not used for trade history in this update
# solana_client = Client("https://api.mainnet-beta.solana.com")

# Database setup
conn = sqlite3.connect("wallets.db", check_same_thread=False)
c = conn.cursor()
c.execute("""
    CREATE TABLE IF NOT EXISTS wallets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        wallet_address TEXT UNIQUE NOT NULL,
        copy_trade INTEGER DEFAULT 0,
        trade_settings TEXT DEFAULT 'all',
        trade_amount REAL DEFAULT 0.0
    )
""")
c.execute("""
    CREATE TABLE IF NOT EXISTS balances (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        token TEXT UNIQUE NOT NULL,
        amount INTEGER DEFAULT 0
    )
""")
conn.commit()
wallet_list_changed = False

# Logging setup
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', 
    level=logging.INFO
)
logger = logging.getLogger(__name__)

def update_balance_var(mint, changed_amount):
    global wallet_balances
    if mint in wallet_balances:
        wallet_balances[mint] = wallet_balances[mint] + changed_amount
    else:
        wallet_balances[mint] = changed_amount
def update_balance(mint):
    # c.execute("SELECT amount FROM balances WHERE token = ?", (mint,))
    # wallet_row = c.fetchone()
    # if not wallet_row:
    #     if balance > 0:
    #         c.execute("INSERT INTO balances (token, amount) VALUES (?, ?)", (mint, balance))
    #         conn.commit()
    #     else:
    #         print(f"Error: No balance of that token: {mint}")
    #         return
    # else:
    #     current_balance = wallet_row[0]
    #     c.execute("UPDATE balances SET amount = ? WHERE token = ?", (current_balance + balance, mint))
    #     conn.commit()
    headers = {"Content-Type": "application/json"}
    payload = {
        "jsonrpc": "2.0",
        "id": 111,
        "method": "getTokenAccountsByOwner",
        "params": [
            base58.b58encode(Keypair.from_base58_string(PRIVATE_KEY).pubkey().__bytes__()).decode('utf-8'),
            {
                "mint": mint
            },
            {
                "encoding": "jsonParsed",
                "commitment": "confirmed"
            }
        ]
    }
    wallet_address = Keypair.from_base58_string(PRIVATE_KEY).pubkey()
    res = requests.post(HELIUS_RPC_URL, headers=headers, data=json.dumps(payload))
    balance = 0
    if "result" in res.json():
        result = res.json()['result']['value']
        if result:
            for account in result:
                if account['account']['data']['parsed']['info']['mint'] == mint:
                    balance = account['account']['data']['parsed']['info']['tokenAmount']['amount']
                    c.execute("UPDATE balances SET amount = ? WHERE token = ?", (int(balance), mint))
                    break
    # res = solana_client.get_token_accounts_by_owner(wallet_address, types.TokenAccountOpts(mint=Pubkey.from_string(mint),encoding="jsonParsed"), commitment="confirmed")
    # print("mint token res:", res.value[0].account.data)
    # if res.value:
    #     c.execute("UPDATE balances SET amount = ? WHERE token = ?", (res.value, mint))
    response = solana_client.get_balance(wallet_address)
    if response.value:
        c.execute("UPDATE balances SET amount = ? WHERE token = ?", (response.value, SOL_MINT_ADDRESS))
    conn.commit()
    load_balances()
    print(f"Balance updated successfully: {mint} -> {balance}")

def load_balances():
    c.execute("SELECT token, amount FROM balances")
    balances = c.fetchall()
    global wallet_balances
    for row in balances:
        wallet_balances[row[0]] = row[1]
    # print(wallet_balances)
def get_balance_db(mint):
    # c.execute("SELECT amount FROM balances WHERE token = ?", (mint,))
    # wallet_row = c.fetchone()
    # if not wallet_row:
    #     print(f"Error: token account not exist: {mint}")
    #     return -1
    # return wallet_row[0]
    global wallet_balances
    if mint in wallet_balances:
        return wallet_balances[mint]
    print(f"Error: token account not exist: {mint}")
    return -1

def store_balance_into_db(wallet_address):
    c.execute("DELETE FROM balances")
    conn.commit()
    headers = {"Content-Type": "application/json"}
    payload = {
        "jsonrpc": "2.0",
        "id": 111,
        "method": "getTokenAccountsByOwner",
        "params": [
            wallet_address,
            {
                "programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
            },
            {
                "encoding": "jsonParsed",
                "commitment": "confirmed"
            }
        ]
    }
    response = solana_client.get_balance(Pubkey.from_string(wallet_address))
    if response.value:
        c.execute("INSERT INTO balances (token, amount) VALUES (?, ?)", (SOL_MINT_ADDRESS, int(response.value)))
    response = requests.post(HELIUS_RPC_URL, headers=headers, data=json.dumps(payload))
    if "result" in response.json():
        result = response.json()['result']['value']
        if result:
            for account in result:
                c.execute("INSERT INTO balances (token, amount) VALUES (?, ?)", (account['account']['data']['parsed']['info']['mint'], int(account['account']['data']['parsed']['info']['tokenAmount']['amount'])))
    conn.commit()
    load_balances()

def get_main_menu():
    keyboard = [
        [InlineKeyboardButton("➕ Add Wallet", callback_data="add_wallet")],
        [InlineKeyboardButton("❌ Remove Wallet", callback_data="remove_wallet")],
        [InlineKeyboardButton("📋 List Wallets", callback_data="list_wallets")],
        [InlineKeyboardButton("📌 Enable Copy Trade", callback_data="copytrade")],
        [InlineKeyboardButton("⚙ Trade Settings", callback_data="trade_settings")],  # New button for trade settings
        [InlineKeyboardButton("🔑 Change My Wallet", callback_data="change_privatekey")],
        [InlineKeyboardButton("⚖ Check My Balance", callback_data="check_balance")],
    ]
    return InlineKeyboardMarkup(keyboard)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.info("Bot started")
    await update.message.reply_text("🚀 Welcome to Solana Copy Trading Bot!", reply_markup=get_main_menu())

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    logger.info(f"Button clicked: {query.data}")
    
    if query.data == "add_wallet":
        await query.message.reply_text("📝 Send wallet in format: <name> <address>")
    elif query.data == "remove_wallet":
        c.execute("SELECT name FROM wallets")
        wallets = c.fetchall()
        logger.info(f"Wallets fetched for removal: {wallets}")
        if not wallets:
            await query.message.reply_text("⚠️ No wallets added.")
        else:
            keyboard = [[InlineKeyboardButton(name[0], callback_data=f"delete_wallet:{name[0]}")] for name in wallets]
            await query.message.reply_text("🔻 Select wallet to remove:", reply_markup=InlineKeyboardMarkup(keyboard))
    elif query.data == "list_wallets":
        c.execute("SELECT * FROM wallets")
        all_wallets = c.fetchall()
        logger.info(f"Full wallets table: {all_wallets}")
        if not all_wallets:
            await query.message.reply_text("⚠️ No wallets added.")
        else:
            # Use wallet name as button label and callback "view_trades:<name>"
            keyboard = [[InlineKeyboardButton(row[1], callback_data=f"view_trades:{row[1]}")] for row in all_wallets]
            await query.message.reply_text("📋 Click a wallet to view trade history:", reply_markup=InlineKeyboardMarkup(keyboard))
    elif query.data == "copytrade":
        c.execute("SELECT name, copy_trade FROM wallets")
        wallets = c.fetchall()
        logger.info(f"Copy trade status for wallets: {wallets}")
        keyboard = [[InlineKeyboardButton(f"{'✅' if w[1] else '❌'} {w[0]}", callback_data=f"toggle_copy:{w[0]}")] for w in wallets]
        await query.message.reply_text("📌 Select wallets for copy trading:", reply_markup=InlineKeyboardMarkup(keyboard))
    elif query.data == "trade_settings":
        c.execute("SELECT name FROM wallets")
        wallets = c.fetchall()
        if not wallets:
            await query.message.reply_text("⚠️ No wallets available for trade settings.")
        else:
            keyboard = [[InlineKeyboardButton(name[0], callback_data=f"trade_settings:{name[0]}")] for name in wallets]
            await query.message.reply_text("⚙ Select a wallet to modify trade settings:", reply_markup=InlineKeyboardMarkup(keyboard))
    elif query.data == "change_privatekey":
        await query.message.reply_text("📝 Please type the private key in this format: key: your_private_key")
    elif query.data == "check_balance":
        await query.message.reply_text("💰 Balance checking...")
        token_balances = fetch_token_balance(base58.b58encode(Keypair.from_base58_string(PRIVATE_KEY).pubkey().__bytes__()).decode('utf-8'))
        if token_balances.__len__() < 1:
            await query.message.reply_text("⚠️ No any tokens in your wallet!")
        else:
            msg = ""
            for acc in token_balances:
                msg = msg + "👛Token: " + acc["token"] + "\n💰Balance: " + "{:.4f}".format(float(acc["value"])) + " USD\n\n"
            await query.message.reply_text(msg)
        


def get_transaction_signers(transaction_signature, api_key):
    # url = f"https://mainnet.helius-rpc.com/?api-key={HELIUS_API_KEY}"
    # payload = {
    #     "jsonrpc":"2.0",
    #     "id":"1",
    #     "method":"getTransaction",
    #     "params":[
    #         transaction_signature,
    #         {"encoding": "jsonParsed", "maxSupportedTransactionVersion":0}
    #     ]
    # }

    # headers = {"Content-Type":"application/json"}
    # response = requests.post(HELIUS_RPC_URL, headers=headers, json=payload)
    response = solana_client.get_transaction(Signature.from_string(transaction_signature), max_supported_transaction_version=0, commitment="confirmed", encoding="jsonParsed")
    while response.value == None:
        response = solana_client.get_transaction(Signature.from_string(transaction_signature), max_supported_transaction_version=0, commitment="confirmed", encoding="jsonParsed")
    return response.value.to_json()
    
    
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Check if we're awaiting a trade amount update
    if "trade_amount_wallet" in context.user_data:
        wallet_name = context.user_data.pop("trade_amount_wallet")
        try:
            new_amount = float(update.message.text.strip())
            c.execute("UPDATE wallets SET trade_amount = ? WHERE name = ?", (new_amount, wallet_name))
            conn.commit()
            await update.message.reply_text(f"💲 Trade amount for {wallet_name} updated to {new_amount}.")
        except ValueError:
            await update.message.reply_text("⚠️ Invalid amount. Please enter a numeric value.")
        return

    # Existing logic to add wallet if no trade amount is pending
    text = update.message.text.strip()
    logger.info(f"Received text: {text}")
    if "key:" in text:
        change_privatekey(text)
        await update.message.reply_text(text=f"Toggled to your new wallet!")
        return
    elif " " in text:
        name, address = text.split(" ", 1)
            
        try:
            c.execute("INSERT INTO wallets (name, wallet_address) VALUES (?, ?)", (name, address))
            conn.commit()
            logger.info(f"Wallet added: {name} ({address})")
            await update.message.reply_text(f"✅ Wallet {name} added successfully!")
        except sqlite3.IntegrityError as e:
            logger.error(f"Wallet {name} already exists: {e}")
            await update.message.reply_text("⚠️ Wallet already exists.")
        c.execute("SELECT * FROM wallets")
        logger.info("Current wallets in DB: " + str(c.fetchall()))
    else:
        await update.message.reply_text("⚠️ Incorrect format. Use: <name> <address>")

def change_privatekey(text):
    privatekey = text.split(":")[1].strip()
    set_key(".env", "PRIVATE_KEY", privatekey)
    global PRIVATE_KEY
    PRIVATE_KEY = privatekey
    store_balance_into_db(base58.b58encode(Keypair.from_base58_string(PRIVATE_KEY).pubkey().__bytes__()).decode('utf-8'))
    
async def delete_wallet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    wallet_name = query.data.split(":")[1]
    logger.info(f"Deleting wallet: {wallet_name}")
    c.execute("DELETE FROM wallets WHERE name = ?", (wallet_name,))
    conn.commit()
    wallet_list_changed = True
    logger.info("Wallet deleted. Current wallets: " + str(c.execute("SELECT * FROM wallets").fetchall()))
    await query.answer(text=f"Wallet {wallet_name} removed!")
    await query.message.reply_text(f"Wallet {wallet_name} removed!")
    await button_handler(update, context)

async def toggle_copy_trade(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    wallet_name = query.data.split(":")[1]
    logger.info(f"Toggling copy trade for wallet: {wallet_name}")
    c.execute("UPDATE wallets SET copy_trade = NOT copy_trade WHERE name = ?", (wallet_name,))
    conn.commit()
    await query.answer(text="Copy trade status updated!")
    await button_handler(update, context)



def get_sol_price():
    """Fetch live SOL price in USD using CoinGecko API."""
    url = "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd"
    try:
        response = requests.get(url)
        response.raise_for_status()
        return response.json()["solana"]["usd"]
    except:
        return 100  # Default fallback SOL price if API fails

def fetch_trade_history(wallet_address):
    """Fetch trade history from Helius API for the past 24 hours with accurate USD conversion and trade tracking."""
    now = datetime.now(timezone.utc)
    one_day_ago = now - timedelta(days=1)  # ⏳ Only the last 24 hours
    cutoff = int(one_day_ago.timestamp())  

    logger.info(f"Fetching trades for {wallet_address} with blockTime >= {cutoff}")

    wallet_address = wallet_address.strip("<>")
    url = f"https://api.helius.xyz/v0/addresses/{wallet_address}/transactions?api-key={HELIUS_API_KEY}"

    try:
        response = requests.get(url)
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.RequestException as e:
        logger.error(f"Error fetching trade history for {wallet_address}: {e}")
        return [], 0, 0.0, 0.0, 0.0  # Return default values if API fails

    sol_price = get_sol_price()  # Fetch latest SOL price in USD
    valid_trades = []
    total_invested_usd = 0.0
    total_earned_usd = 0.0
    winning_trades = 0
    trade_count = 0
    seen_signatures = set()  # Prevent duplicate transactions

    # 🔎 **DEX Programs (Raydium, Jupiter, Pump.fun)**
    dex_programs = {
        "Raydium": "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
        "Pump.fun": "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
        "Jupiter": "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
    }

    for tx in data:
        try:
            block_time = tx.get("timestamp")
            signature = tx.get("signature", "N/A")

            # ✅ Ensure transaction is **within 24 hours** and **not duplicated**
            if not block_time or block_time < cutoff or signature in seen_signatures:
                continue

            seen_signatures.add(signature)

            trade_detected = False
            trade_source = "Unknown"
            invested_usd = 0.0
            earned_usd = 0.0

            # 🔎 **1️⃣ Detect Token Transfers (Buys & Sells)**
            token_transfers = tx.get("tokenTransfers", [])
            for transfer in token_transfers:
                amount_raw = float(transfer.get("tokenAmount", 0))
                decimals = int(transfer.get("rawTokenAmount", {}).get("decimals", 0))
                amount = amount_raw / (10 ** decimals) if decimals > 0 else amount_raw

                from_account = transfer.get("fromUserAccount")
                to_account = transfer.get("toUserAccount")
                mint = transfer.get("mint", "").lower()

                # ✅ Convert to USD properly (only if SOL)
                amount_in_usd = amount * sol_price if "sol" in mint else amount  # Proper conversion

                if from_account == wallet_address:
                    invested_usd += amount_in_usd  # ✅ Track SOL spent (buying)
                if to_account == wallet_address:
                    earned_usd += amount_in_usd  # ✅ Track SOL received (selling)

                trade_detected = True
                trade_source = "Token Swap"

            # 🔎 **2️⃣ Detect Swap Events (DEX Trades)**
            swap_event = tx.get("events", {}).get("swap", None)
            if swap_event:
                trade_detected = True
                trade_source = "DEX Swap"

            # 🔎 **3️⃣ Detect DEX Platform (Pump.fun, Jupiter, Raydium)**
            instructions = tx.get("instructions", [])
            for instr in instructions:
                program_id = instr.get("programId", "").lower()
                for dex_name, dex_program in dex_programs.items():
                    if program_id == dex_program:
                        trade_detected = True
                        trade_source = dex_name  # ✅ Set trade type (Pump.fun, Jupiter, etc.)
                        break

            # ✅ **Only count trades with valid investment or earnings**
            if trade_detected and (invested_usd > 0 or earned_usd > 0):
                trade_count += 1
                total_invested_usd += invested_usd
                total_earned_usd += earned_usd

                # ✅ Fix: Only count **winning trades** when net profit is significantly positive
                net_profit = earned_usd - invested_usd
                if net_profit > 0:  # Ignore minor balance shifts
                    winning_trades += 1

                time_str = datetime.utcfromtimestamp(block_time).strftime("%Y-%m-%d %H:%M:%S")
                trade_entry = (
                    f"[{trade_source}] Signature: {signature} at {time_str}\n"
                    f"💰 Invested: ${invested_usd:.2f}, 💵 Earned: ${earned_usd:.2f}, 📊 Net: ${net_profit:.2f}"
                )
                valid_trades.append(trade_entry)

        except Exception as e:
            logger.error(f"Error processing transaction {signature}: {e}")
            continue

    # ✅ **Fix: Correct Winning Rate Calculation**
    winning_rate = (winning_trades / trade_count * 100) if trade_count > 0 else 0

    logger.info(f"✅ Total Trades: {trade_count}, Winning Trades: {winning_trades}")
    logger.info(f"✅ Total Invested (USD): ${total_invested_usd:.2f}, Total Earned (USD): ${total_earned_usd:.2f}")
    logger.info(f"✅ Winning Rate: {winning_rate:.2f}%")

    return valid_trades, trade_count, winning_rate, total_invested_usd, total_earned_usd


async def view_trades(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle viewing trades for a selected wallet."""
    query = update.callback_query
    wallet_name = query.data.split(":")[1]
    logger.info(f"Viewing trades for wallet: {wallet_name}")
    await query.answer()

    # Get wallet address
    c.execute("SELECT wallet_address FROM wallets WHERE name = ?", (wallet_name,))
    wallet_row = c.fetchone()
    if not wallet_row:
        await query.message.edit_text(f"⚠️ Wallet {wallet_name} not found.")
        return

    wallet_address = wallet_row[0]

    # Show loading message
    await query.message.edit_text(f"🔄 Fetching trades for {wallet_name} (Last 24 hours)...")

    # Fetch trades
    trades, total_trades, winning_rate, total_invested_usd, total_earned_usd = fetch_trade_history(wallet_address)

    if trades:
        msg_parts = [f"📊 **Trade Summary for {wallet_name} (Last 24 Hours)**\n"]
        
        # Add summary stats
        net_profit = total_earned_usd - total_invested_usd
        msg_parts.append(f"📈 **Total Trades:** {total_trades}")
        msg_parts.append(f"💰 **Total Invested:** ${total_invested_usd:.2f}")
        msg_parts.append(f"💵 **Total Earned:** ${total_earned_usd:.2f}")
        msg_parts.append(f"📊 **Net Profit:** ${net_profit:.2f}")
        msg_parts.append(f"🏆 **Winning Rate:** {winning_rate:.2f}%")
        
        # Add recent trades (limit last 10 trades)
        msg_parts.append("\n🔍 **Recent Trades:**")
        for trade in trades[-10:]:  # Limit last 10 trades
            msg_parts.append(trade)

        msg = "\n".join(msg_parts)
        if len(msg) > 4096:  # Telegram message limit
            msg = msg[:4093] + "..."

    else:
        msg = f"⚠️ No trades found for {wallet_name} in the last 24 hours."

    logger.info(f"Trade history message for {wallet_name}: {msg}")
    await query.message.edit_text(msg)

# Define known DEX program IDs
DEX_PROGRAMS = {
    "Raydium": "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
    "Pump.fun": "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
    "Jupiter": "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4",
}

def execute_copy_trade(wallet, txn_details, txn_response):
    """Executes a copy trade instantly on Raydium or Pump.fun using Helius API."""
    print("got into execute_copy_trade func: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
    try:
        txn_signature = txn_details.get("value", {}).get("signature", "N/A")
        logs = txn_details.get("value", {}).get("logs", [])
        print("got logs in the execute_copy_trade func: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        # logger.info(f"⚡ Executing trade for {wallet} - TX: {txn_signature}")
        # logger.info(f"🔍 TX Details: {json.dumps(txn_details, indent=2)}")

        # ✅ Identify the DEX
        dex_used = None
        for dex, program_id in DEX_PROGRAMS.items():
            if program_id in json.dumps(logs):
                dex_used = dex
                break
        print("got dex in the execute_copy_trade func: ", dex_used, datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        if not dex_used:
            # logger.warning(f"❌ No known DEX found in transaction {txn_signature}. Skipping trade.")
            # await send_telegram_message(f"⚠️ Skipped trade for {wallet}. Reason: No recognized DEX found.")
            return

        # logger.info(f"✅ Detected {dex_used} trade for {wallet}. Checking trade amount...")

        # ✅ Fetch trade details from database
        print("before fetching wallet db info: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        c.execute("SELECT trade_amount FROM wallets WHERE wallet_address = ?", (wallet,))
        row = c.fetchone()
        max_buy_amount = int(float(row[0]) * 1e9) if row else 0
        print("after fetching wallet db info: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])

        # ✅ Extract trade data (swap amounts, tokens)
        print("before getting trade data: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        trade_data = fetch_transaction_details(txn_response, wallet)
        print("after getting trade data: ", trade_data, datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        if not trade_data:
            # logger.warning(f"⚠️ Could not extract trade data for TX {txn_signature}")
            return
        # result = asyncio.run(send_telegram_message(f"📈 Trading detected for wallet {wallet}.\nTransaction: {txn_signature}\nDEX: {dex_used}\n\n🚀 🚀 🚀 🚀 🚀 🚀 Copy Trading now..."))
        # await send_telegram_message(f"📈 Trading detected for wallet {wallet}.\nTransaction: {txn_signature}\nDEX: {dex_used}\n\n🚀 🚀 🚀 🚀 🚀 🚀 Copy Trading now...")
        base_token = trade_data["base_token"]
        quote_token = trade_data["quote_token"]
        swap_amount = trade_data["amount"]
        swap_sol_amount = trade_data["solamount"]
        transaction_type = trade_data["type"]
        recent_block_hash = trade_data["recentBlockhash"]
        # logger.info(f"🔄 Copying trade: {swap_amount} {base_token} → {quote_token} on {dex_used}")

        # ✅ Execute the trade
        txn_hash = send_trade_to_dex(wallet, swap_amount, swap_sol_amount, base_token, quote_token, dex_used, transaction_type, max_buy_amount, recent_block_hash)
        # txn_hash = await send_trade_to_ray_dex(wallet, swap_amount, base_token, quote_token, dex_used, transaction_type, max_buy_amount)

        if txn_hash:
            send_telegram_message(f"🚀 Copy trade executed for {wallet}!\n🔗 OriginTX: {txn_signature}\n🔗 CopyTX: {txn_hash}")
    except Exception as e:
        logger.error(f"🔥 Error in execute_copy_trade: {e}")
        # await send_telegram_message(f"❌ Trade execution error: {str(e)}")

def fetch_transaction_details(txn_data, wallet):
    data = json.loads(txn_data)
    pre_token_datas = data["meta"]["preTokenBalances"]
    post_token_datas = data["meta"]["postTokenBalances"]
    sol_addr = "So11111111111111111111111111111111111111112"
    pre_token = ""
    post_token = ""
    pre_sol_token = ""
    post_sol_token = ""
    amount = 0
    sol_amount = 0
    for token_data in pre_token_datas:
        if token_data["mint"] != sol_addr and token_data["owner"] == wallet:
            pre_token = token_data
            break
    for token_data in pre_token_datas:
        if token_data["mint"] == sol_addr and token_data["owner"] != wallet and token_data["uiTokenAmount"]["uiAmount"]:
            pre_sol_token = token_data
            break
    for token_data in post_token_datas:
        if token_data["mint"] != sol_addr and token_data["owner"] == wallet:
            post_token = token_data
            break
    for token_data in post_token_datas:
        if token_data["mint"] == sol_addr and token_data["owner"] != wallet and token_data["uiTokenAmount"]["uiAmount"]:
            post_sol_token = token_data
            break
    if pre_sol_token == "" or post_sol_token == "":
        curve_address, _ = Pubkey.find_program_address([BONDING_CURVE_SEED, Pubkey.from_string(post_token["mint"]).__bytes__()], PUMP_PROGRAM_ID)
        inner_instructions = data["meta"]["innerInstructions"]
        for instructions in inner_instructions:
            for instr in instructions["instructions"]:
                if "parsed" in instr:
                    if "destination" in instr["parsed"]["info"] and "source" in instr["parsed"]["info"]:
                        if instr["parsed"]["info"]["destination"] == base58.b58encode(curve_address.__bytes__()).decode('utf-8') and instr["parsed"]["info"]["source"] == wallet:
                            sol_amount = int(instr["parsed"]["info"]["lamports"])
    else:
        sol_amount = abs(int(pre_sol_token["uiTokenAmount"]["amount"]) - int(post_sol_token["uiTokenAmount"]["amount"]))

    if pre_token == "":
        amount = 0 - int(post_token["uiTokenAmount"]["amount"] if post_token["uiTokenAmount"]["amount"] else 0)
    else:
        amount = int(pre_token["uiTokenAmount"]["amount"] if pre_token["uiTokenAmount"]["amount"] else 0) - int(post_token["uiTokenAmount"]["amount"] if post_token["uiTokenAmount"]["amount"] else 0)
    recentblockhash = data["transaction"]["message"]["recentBlockhash"]
    print("amount: ", amount)

    if amount > 0:
        return {
            "base_token": post_token["mint"],
            "quote_token": sol_addr,
            "amount": amount,
            "type": "sell",
            "solamount": sol_amount,
            "recentBlockhash": recentblockhash
        }
    else:
        return {
            "base_token": sol_addr,
            "quote_token": post_token["mint"],
            "amount": -1 * amount,
            "type": "buy",
            "solamount": sol_amount,
            "recentBlockhash": recentblockhash
        }

def fetch_token_balance(wallet_address):
    sol_price_usd = get_sol_price()
    headers = {"Content-Type": "application/json"}
    payload = {
        "jsonrpc": "2.0",
        "id": 111,
        "method": "getTokenAccountsByOwner",
        "params": [
            wallet_address,
            {
                "programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
            },
            {
                "encoding": "jsonParsed",
                "commitment": "confirmed"
            }
        ]
    }
    token_balances = []
    response = solana_client.get_balance(Pubkey.from_string(wallet_address))
    if response:
        token_balances.append({"token": SOL_MINT_ADDRESS, "value": int(response.value) / 1e9 * sol_price_usd})
    response = requests.post(HELIUS_RPC_URL, headers=headers, data=json.dumps(payload))
    if "result" in response.json():
        result = response.json()['result']['value']
        if result:
            for account in result:
                if int(account['account']['data']['parsed']['info']['tokenAmount']['amount']) > 0:
                    token_mint = Pubkey.from_string(account['account']['data']['parsed']['info']['mint'])
                    curve_address, _ = Pubkey.find_program_address([BONDING_CURVE_SEED, token_mint.__bytes__()], PUMP_PROGRAM_ID)
                    res = solana_client.get_account_info(curve_address)
                    
                    if res.value:
                        virtual_token_reserve = read_big_uint_le(base64.b64decode(json.loads(res.to_json())["result"]["value"]["data"][0]), PUMP_CURVE_STATE_OFFSETS["VIRTUAL_TOKEN_RESERVES"], 8)
                        virtual_sol_reserve = read_big_uint_le(base64.b64decode(json.loads(res.to_json())["result"]["value"]["data"][0]), PUMP_CURVE_STATE_OFFSETS["VIRTUAL_SOL_RESERVES"], 8)
                        if virtual_sol_reserve == 0 or virtual_token_reserve == 0:
                            raydium_res = requests.get(f"https://api-v3.raydium.io/pools/info/mint?mint1={account['account']['data']['parsed']['info']['mint']}&mint2=So11111111111111111111111111111111111111112&poolType=all&poolSortField=default&sortType=desc&pageSize=1&page=1")
                            if raydium_res.status_code == 200 and raydium_res.json()["data"]["data"].__len__() < 1:
                                continue
                            else:
                                res_data = raydium_res.json()["data"]["data"][0]
                                price = float(res_data["mintAmountA"]) / float(res_data["mintAmountB"]) if float(res_data["mintAmountB"]) > 0 else 0
                                token_balances.append({"token": account['account']['data']['parsed']['info']['mint'], "value": price * sol_price_usd * int(account['account']['data']['parsed']['info']['tokenAmount']['amount']) / 1e6})
                        else:
                            token_price_in_usd = virtual_sol_reserve / virtual_token_reserve * int(account['account']['data']['parsed']['info']['tokenAmount']['amount']) / 1e9 * sol_price_usd
                            token_balances.append({"token": account['account']['data']['parsed']['info']['mint'], "value": token_price_in_usd})
                    else:
                        raydium_res = requests.get(f"https://api-v3.raydium.io/pools/info/mint?mint1={account['account']['data']['parsed']['info']['mint']}&mint2=So11111111111111111111111111111111111111112&poolType=all&poolSortField=default&sortType=desc&pageSize=1&page=1")
                        if raydium_res.status_code == 200 and raydium_res.json()["data"]["data"].__len__() < 1:
                            continue
                        else:
                            res_data = raydium_res.json()["data"]["data"][0]
                            price = float(res_data["mintAmountA"]) / float(res_data["mintAmountB"]) if float(res_data["mintAmountB"]) > 0 else 0
                            token_balances.append({"token": account['account']['data']['parsed']['info']['mint'], "value": price * sol_price_usd * int(account['account']['data']['parsed']['info']['tokenAmount']['amount']) / 1e6})
        return token_balances
    else:
        return token_balances
        
def get_token_balance(wallet_address, token_mint_address, helius_api_key):
    
    url = f"https://mainnet.helius-rpc.com/?api-key={helius_api_key}"
    headers = {"Content-Type": "application/json"}
    payload = {
        "jsonrpc": "2.0",
        "id": 111,
        "method": "getTokenAccountsByOwner",
        "params": [
            wallet_address,
            {
                "mint": token_mint_address
            },
            {
                "encoding": "jsonParsed",
                "commitment": "confirmed"
            }
        ]
    }
    if token_mint_address == SOL_MINT_ADDRESS:
        response = solana_client.get_balance(Pubkey.from_string(wallet_address))
        if response:
            return int(response.value)
    else:
        response = requests.post(url, headers=headers, data=json.dumps(payload))
        if "result" in response.json():
            result = response.json()['result']['value']
            if result:
                for account in result:
                    if account['account']['data']['parsed']['info']['mint'] == token_mint_address:
                        balance = account['account']['data']['parsed']['info']['tokenAmount']['amount']
                        return int(balance)
            return 0
        else:
            print(f"Error: {response.status_code}, {response.text}")
            return None
    # response = solana_client.get_token_accounts_by_owner(Pubkey.from_string(wallet_address), types.TokenAccountOpts(mint=Pubkey.from_string(token_mint_address), encoding="jsonParsed"))
    
        
        
def send_trade_to_dex(wallet, amount, sol_amount, base_token, quote_token, dex, transaction_type, max_buy_amount, recent_block_hash):
    print("start1: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
    sender_keypair = Keypair.from_base58_string(PRIVATE_KEY)
    amount = int(amount)
    # balance = get_token_balance(base58.b58encode(sender_keypair.pubkey().__bytes__()).decode('utf-8'), base_token, HELIUS_API_KEY)
    balance = get_balance_db(base_token)
    in_amount = 0
    out_amount = 0
    print("got balance of basetoken: ", balance, "  ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
    if balance <= 0 or amount <= 0:
        # await send_telegram_message(f"❌ Trade execution failed for {wallet}. Reason: No amount of {base_token} in your wallet")
        return None
    if transaction_type == "buy":
        if balance < max_buy_amount:
            return None
        else:
            in_amount = min(sol_amount, max_buy_amount)
            out_amount = int(amount / sol_amount * in_amount)
    else:
        in_amount = min(amount, balance)
    if dex != "Pump.fun":
        print("start in Jup: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        quote_res = get_quote(base_token, quote_token, in_amount)
        print("got first quote: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        if quote_res:
            # if transaction_type == "buy":
            #     print("AMOUNT: ", quote_res["inAmount"], "//", balance, "//", max_buy_amount)
            #     if int(quote_res["inAmount"]) > min(balance, max_buy_amount):
            #         in_amount = min(max_buy_amount, balance)
            #         quote_res = get_quote(base_token, quote_token, in_amount, dex, "sell")
            # else:
            #     if balance < in_amount:
            #         in_amount = balance
            #         quote_res = get_quote(base_token, quote_token, in_amount, dex, "sell")
            print("before send to jup_swap: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
            swap_res = build_swap_transaction_jup(quote_res, sender_keypair)
            print("got jup_swap res: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
            if swap_res:
                tx_response = send_swap_transaction(swap_res.json())
                print("got txn res from jup: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3], "\n\n")
                if tx_response:
                    txn_hash = tx_response['result']
                    update_balance_var(base_token if quote_token == SOL_MINT_ADDRESS else quote_token, -1 * in_amount if transaction_type == "sell" else out_amount)
                    update_balance(base_token if quote_token == SOL_MINT_ADDRESS else quote_token)
                    # if not confirm_transaction(sender_keypair, base_token, quote_token, amount, dex):
                    #     return None
                    return txn_hash
                else:
                    # await send_telegram_message(f"❌ Trade execution failed for {wallet}. Reason: Transaction Failed")
                    return None
            else:
                # await send_telegram_message(f"❌ Trade execution failed for {wallet}. Reason: Invalid Swap Response")
                return None
        else:
            if transaction_type == "sell":
                in_amount = min(balance, amount)
            else:
                if balance < max_buy_amount:
                    return None
                else:
                    in_amount = int(amount / sol_amount * min(max_buy_amount, sol_amount))
            txn_result = send_swap_for_sniper(quote_token if transaction_type == "buy" else base_token, in_amount, transaction_type, recent_block_hash)
            if txn_result:
                txn_hash = txn_result["result"]
                if quote_token == SOL_MINT_ADDRESS:
                    update_balance_var(base_token, -1 * in_amount)
                    update_balance(base_token)
                else:
                    update_balance_var(quote_token, out_amount)
                    update_balance(quote_token)
                    
            else:
                return None
            return txn_hash
    else:
        print("start in pump.fun: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])

        if transaction_type == "sell":
            in_amount = min(balance, amount)
        else:
            if balance < max_buy_amount:
                return None
            else:
                in_amount = int(amount / sol_amount * min(max_buy_amount, sol_amount))
        print("before start for sniper: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        txn_result = send_swap_for_sniper(quote_token if transaction_type == "buy" else base_token, in_amount, transaction_type, recent_block_hash)
        print("got txn result for sniper: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3], "\n\n")
        if txn_result:
            txn_hash = txn_result["result"]
            print("before Balance database updating", txn_hash)
            if quote_token == SOL_MINT_ADDRESS:
                update_balance_var(base_token, -1 * in_amount)
                update_balance(base_token)
            else:
                update_balance_var(quote_token, out_amount)
                update_balance(quote_token)
        else:
            return None
        print("Balance database updated!")
        return txn_hash
    
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def thread_call(data, tracked_addresses):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(treat_socket_data(data, tracked_addresses))
async def track_mempool():
    """Tracks transactions in the Solana mempool and triggers copy trades, with auto-reconnect."""
    store_balance_into_db(base58.b58encode(Keypair.from_base58_string(PRIVATE_KEY).pubkey().__bytes__()).decode('utf-8'))
    while True:
        try:
            async with websockets.connect(HELIUS_WS_URL) as ws:
                c.execute("SELECT wallet_address FROM wallets WHERE copy_trade = 1")
                tracked_wallets = c.fetchall()

                if not tracked_wallets:
                    time.sleep(30)
                    continue
                tracked_addresses = [row[0].strip("<>") for row in tracked_wallets]

                for wallet in tracked_addresses:
                    wallet = wallet.strip()
                    subscribe_message = json.dumps({
                        "jsonrpc": "2.0",
                        "id": 11,
                        "method": "logsSubscribe",
                        "params": [{"mentions": [wallet]}, {"commitment": "confirmed"}]
                    })
                    await ws.send(subscribe_message)
                wallet_list_changed = False

                while True:
                    try:
                        if wallet_list_changed:
                            break
                        message = await ws.recv()
                        print("Data Received from rpc node: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
                        data = json.loads(message)
                        loop = asyncio.get_event_loop()
                        loop.run_in_executor(None, treat_socket_data, data, tracked_addresses)
                        await asyncio.sleep(0.1)
                    except websockets.ConnectionClosed as e:
                        break

        except Exception as e:
            logger.error(f"❌ Error in track_mempool: {e}. Retrying in 1 seconds...")
        await asyncio.sleep(1)

def treat_socket_data(data, tracked_addresses):
    print("Get into the treat_socket_data func ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
    if "params" in data:
        txn_details = data["params"]["result"]
        txn_signature = txn_details.get("value", {}).get("signature", "N/A")
        print("before getting transaction signers: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        txn_response = get_transaction_signers(txn_signature, HELIUS_API_KEY)
        print("after getting transaction signers: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        for wallet in tracked_addresses:
            if wallet in json.dumps(txn_response):  # ✅ Check JSON string for wallet mentions
                execute_copy_trade(wallet, txn_details, txn_response)
                
async def set_trade_amount(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    wallet_name = query.data.split(":")[1]
    await query.answer()
    await query.message.reply_text(f"💲 Please send the new trade amount for wallet {wallet_name}:")
    # Save wallet name in user_data to check the next message
    context.user_data["trade_amount_wallet"] = wallet_name

async def trade_settings(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    wallet_name = query.data.split(":")[1]
    # Retrieve current settings for display
    c.execute("SELECT trade_settings, trade_amount FROM wallets WHERE name = ?", (wallet_name,))
    row = c.fetchone()
    current_settings = row[0] if row else "all"
    current_amount = row[1] if row else 0.0

    keyboard = [
        [InlineKeyboardButton("✅ All Trades", callback_data=f"update_trade_setting:{wallet_name}:all")],
        [InlineKeyboardButton("🟠 Raydium Only", callback_data=f"update_trade_setting:{wallet_name}:raydium")],
        [InlineKeyboardButton("🔵 Pump.fun Only", callback_data=f"update_trade_setting:{wallet_name}:pumpfun")],
        [InlineKeyboardButton("🟡 Jupiter Only", callback_data=f"update_trade_setting:{wallet_name}:jupiter")],
        [InlineKeyboardButton("💲 Set Trade Amount", callback_data=f"set_trade_amount:{wallet_name}")],
        [InlineKeyboardButton("🔙 Back", callback_data="trade_settings")]
    ]
    
    await query.message.edit_text(
        f"⚙️ **Modify trade settings for {wallet_name}:**\n"
        f"Current Settings: {current_settings}\n"
        f"Current Trade Amount: {current_amount}",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


async def set_trade_options(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show trade settings options when a user selects a wallet."""
    query = update.callback_query
    wallet_name = query.data.split(":")[1]
    
    keyboard = [
        [InlineKeyboardButton("✅ All Trades", callback_data=f"trade_update:{wallet_name}:all")],
        [InlineKeyboardButton("🔵 Raydium", callback_data=f"trade_update:{wallet_name}:raydium")],
        [InlineKeyboardButton("🟢 Pump.fun", callback_data=f"trade_update:{wallet_name}:pumpfun")],
        [InlineKeyboardButton("🟡 Jupiter", callback_data=f"trade_update:{wallet_name}:jupiter")],
        [InlineKeyboardButton("🔙 Back", callback_data="trade_settings")]
    ]
    
    await query.message.edit_text(f"⚙️ Select trade type for {wallet_name}:", reply_markup=InlineKeyboardMarkup(keyboard))

async def update_trade_setting(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    logger.info(f"Button clicked: {query.data}")  # Debugging log

    try:
        _, wallet_name, trade_type = query.data.split(":")
        
        c.execute("UPDATE wallets SET trade_settings = ? WHERE name = ?", (trade_type, wallet_name))
        conn.commit()
        
        logger.info(f"Trade setting updated: {trade_type} for wallet {wallet_name}")

        await query.answer(f"Trade setting updated: {trade_type.capitalize()}")
        await trade_settings(update, context)  # Return to settings menu
    except Exception as e:
        logger.error(f"Error updating trade settings: {e}")
        await query.answer("⚠️ Error updating settings")


async def toggle_trade_preference(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Enable or disable a specific trade type for a wallet."""
    query = update.callback_query
    wallet_name, trade_type = query.data.split(":")[1], query.data.split(":")[2]
    await query.answer()

    # Fetch current settings
    c.execute("SELECT trade_settings FROM wallets WHERE name = ?", (wallet_name,))
    row = c.fetchone()
    current_settings = row[0] if row else "all"

    # Convert to set for easy toggling
    settings_set = set(current_settings.split(",")) if current_settings != "all" else set(["raydium", "pumpfun", "jupiter"])

    # Toggle the setting
    if trade_type in settings_set:
        settings_set.remove(trade_type)
    else:
        settings_set.add(trade_type)

    # Convert back to string
    new_settings = ",".join(settings_set) if settings_set else "none"

    # Update database
    c.execute("UPDATE wallets SET trade_settings = ? WHERE name = ?", (new_settings, wallet_name))
    conn.commit()

    # Refresh menu
    # await set_trade_preferences(update, context)


def send_telegram_message(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    logger.info(f"Sending Telegram message: {message}")
    requests.post(url, {"chat_id": TELEGRAM_CHAT_ID, "text": message})


async def main():
    application = Application.builder().token(TELEGRAM_BOT_TOKEN).build()
    
    # Command and text handlers
    application.add_handler(CommandHandler("start", start))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    
    # General button handler for static buttons
    application.add_handler(CallbackQueryHandler(
        button_handler, pattern="^(add_wallet|remove_wallet|list_wallets|copytrade|trade_settings|change_privatekey|check_balance)$"
    ))
    
    # Specific callback handlers
    application.add_handler(CallbackQueryHandler(delete_wallet, pattern="^delete_wallet:"))
    application.add_handler(CallbackQueryHandler(toggle_copy_trade, pattern="^toggle_copy:"))
    application.add_handler(CallbackQueryHandler(view_trades, pattern="^view_trades:"))
    application.add_handler(CallbackQueryHandler(trade_settings, pattern="^trade_settings:"))
    application.add_handler(CallbackQueryHandler(update_trade_setting, pattern="^update_trade_setting:"))
    application.add_handler(CallbackQueryHandler(set_trade_amount, pattern="^set_trade_amount:"))
    application.add_handler(CallbackQueryHandler(change_privatekey, pattern="^key:"))
    
    # 🚀 **Start Copy Trading in the Background**
    loop = asyncio.get_running_loop()
    loop.create_task(track_mempool())

    logger.info("Bot is running and tracking trades...")
    await application.run_polling()

def get_quote(from_token_mint, to_token_mint, amount):
    # if transaction_type == "buy":
    #     swapMode = "ExactOut"
    # else:
    #     swapMode = "ExactIn"
    params = {
        'inputMint': from_token_mint,
        'outputMint': to_token_mint,
        'amount': amount,
        'slippageBps': 1000,
        'swapMode': "ExactIn",
    }
    
    headers = {
        'Accept': 'application/json'
    }
    response = requests.get(JUPITER_QUOTE_URI, headers=headers, params=params)
    if response.status_code == 200:
        return response.json()
    else:
        print(f"Error getting swap route: {response.json()}")
        return None

def build_swap_transaction_jup(quote_res: any, wallet: Keypair):
    if quote_res:
        body = {
            'quoteResponse': quote_res,
            'userPublicKey': base58.b58encode(wallet.pubkey().__bytes__()).decode('utf-8'),
            'dynamicComputeUnitLimit': True,
            'wrapAndUnwrapSol': True,
            'dynamicSlippage': True,
            'prioritizationFeeLamports': {
            'priorityLevelWithMaxLamports': {
                'maxLamports': 100000,
                'priorityLevel': "veryHigh"
            }
            }
        }
        headers = {
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }
        response = requests.post(JUPITER_SWAP_URP, headers=headers, data=json.dumps(body))
        if response.status_code == 200:
            return response  # Get the first best route
        else:
            print(f"Error getting swap res: {response.json()}")
            return None
    else:
        return None


def send_swap_transaction(swapResponse):
    # Create the transaction
    sender_keypair = Keypair.from_base58_string(PRIVATE_KEY)
    if swapResponse["simulationError"]:
        print("Simulation Error: ", swapResponse["simulationError"])
        return None
    swap_instruction = swapResponse["swapTransaction"]
    transaction = VersionedTransaction.from_bytes(base64.b64decode(swap_instruction))
    signature = sender_keypair.sign_message(to_bytes_versioned(transaction.message))
    signed_transaction = VersionedTransaction.populate(transaction.message, [signature])
    tx_response = solana_client.send_transaction(signed_transaction, types.TxOpts(skip_preflight=True, skip_confirmation=False, preflight_commitment="confirmed"))
    return json.loads(tx_response.to_json())

def read_big_uint_le(buf: bytes, offset: int, length: int) -> int:
    if length == 1:
        return struct.unpack_from('<B', buf, offset)[0]  # unsigned 8-bit
    elif length == 2:
        return struct.unpack_from('<H', buf, offset)[0]  # unsigned 16-bit
    elif length == 4:
        return struct.unpack_from('<I', buf, offset)[0]  # unsigned 32-bit
    elif length == 8:
        return struct.unpack_from('<Q', buf, offset)[0]  # unsigned 64-bit
    else:
        raise ValueError(f"unsupported data size ({length} bytes)")


def send_swap_for_sniper(mintAddress: str, amount: int, transactionType: str, latest_blockhash):
    print("got in the swap for sniper func: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3], mintAddress, amount, transactionType, latest_blockhash)
    sender_keypair = Keypair.from_base58_string(PRIVATE_KEY)
    token_mint = Pubkey.from_string(mintAddress)
    curve_address, _ = Pubkey.find_program_address([BONDING_CURVE_SEED, token_mint.__bytes__()], PUMP_PROGRAM_ID)
    associated_curve_address, _ = Pubkey.find_program_address([curve_address.__bytes__(), TOKEN_PROGRAM_ID.__bytes__(), token_mint.__bytes__()], ASSOCIATED_TOKEN_PROGRAM_ID)
    associated_user_address = get_associated_token_address(sender_keypair.pubkey(), token_mint)
    event_authority_address, _ = Pubkey.find_program_address([b"__event_authority"], PUMP_PROGRAM_ID)
    compute_limit_instruction = set_compute_unit_limit(100000)
    compute_price_instruction = set_compute_unit_price(40000)
    instruction = ""
    if transactionType == "buy":
        # print("before sending to curve_Address: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        # res = solana_client.get_account_info(curve_address)
        # print("got curve address info: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3], "//", res.to_json(), "//", curve_address)
        # if res.value:
        #     virtual_token_reserve = read_big_uint_le(base64.b64decode(json.loads(res.to_json())["result"]["value"]["data"][0]), PUMP_CURVE_STATE_OFFSETS["VIRTUAL_TOKEN_RESERVES"], 8)
        #     virtual_sol_reserve = read_big_uint_le(base64.b64decode(json.loads(res.to_json())["result"]["value"]["data"][0]), PUMP_CURVE_STATE_OFFSETS["VIRTUAL_SOL_RESERVES"], 8)
        #     if virtual_sol_reserve == 0 or virtual_token_reserve == 0:
        #         return None
        #     max_token_amount = int(virtual_token_reserve / virtual_sol_reserve * max_sol_amount)
        #     if max_token_amount < amount:
        #         amount = max_token_amount
        buy_args = BuyArgs({
            "amount": amount,
            "max_sol_cost": 2970000990
        })
        accounts = BuyAccounts({
            "global_": Pubkey.from_string("4wTV1YmiEkRvAtNtsSGPtUrqRYQMe5SKy2uB4Jjaxnjf"),
            "fee_recipient": Pubkey.from_string("CebN5WGQ4jvEPvsVU4EoHEpgzq1VV7AbicfhtW4xC9iM"),
            "mint": token_mint,
            "bonding_curve": curve_address,
            "associated_bonding_curve": associated_curve_address,
            "associated_user": associated_user_address,
            "user": sender_keypair.pubkey(),
            "event_authority": event_authority_address,
            "program": PUMP_PROGRAM_ID
        })
        instruction = buy(buy_args, accounts, PUMP_PROGRAM_ID)
    else:
        sell_args = SellArgs({
            "amount": amount,
            "min_sol_output": 0
        })
        
        accounts = SellAccounts({
                "global_": Pubkey.from_string("4wTV1YmiEkRvAtNtsSGPtUrqRYQMe5SKy2uB4Jjaxnjf"),
                "fee_recipient": Pubkey.from_string("CebN5WGQ4jvEPvsVU4EoHEpgzq1VV7AbicfhtW4xC9iM"),
                "mint": token_mint,
                "bonding_curve": curve_address,
                "associated_bonding_curve": associated_curve_address,
                "associated_user": associated_user_address,
                "user": sender_keypair.pubkey(),
                "event_authority": event_authority_address,
                "program": PUMP_PROGRAM_ID
            })
        instruction = sell(sell_args, accounts, PUMP_PROGRAM_ID)

    print("before getting latest blockhash: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
    # blockInfo = json.loads(solana_client.get_latest_blockhash("processed").value.to_json())
    print("got latest blockhash: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
    # recent_blockhash = Hash.from_string(blockInfo.get("blockhash"))
    # recent_blockheight = blockInfo.get("lastValidBlockHeight")
    recent_blockhash = Hash.from_string(latest_blockhash)
    
    transaction = Transaction([sender_keypair], Message([compute_limit_instruction, compute_price_instruction, instruction], sender_keypair.pubkey()), recent_blockhash)
    # if json.loads(solana_client.get_account_info(associated_user_address).to_json())["result"]["value"] == None:
    if get_balance_db(mintAddress) < 0:
        initialize_instruction = create_associated_token_account(sender_keypair.pubkey(), sender_keypair.pubkey(), token_mint, TOKEN_PROGRAM_ID)
        transaction = Transaction([sender_keypair], Message([compute_limit_instruction, compute_price_instruction, initialize_instruction, instruction], sender_keypair.pubkey()), recent_blockhash)
    transaction.sign([sender_keypair], recent_blockhash)
    try:
        print("before send transaction: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        tx_response = solana_client.send_transaction(transaction, types.TxOpts(skip_preflight=True, skip_confirmation=False, preflight_commitment="confirmed"))
        print("got tx response for succeed: ", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3])
        # if not confirm_transaction(sender_keypair, mintAddress, SOL_MINT_ADDRESS, amount, "Pump.fun"):
        #     return None
        return json.loads(tx_response.to_json())
    except Exception:
        return None
        # return await send_swap_for_sniper(mintAddress, amount, transactionType, max_sol_amount)
        
def sell_all_tokens(wallet_address):
    headers = {"Content-Type": "application/json"}
    payload = {
        "jsonrpc": "2.0",
        "id": 111,
        "method": "getTokenAccountsByOwner",
        "params": [
            wallet_address,
            {
                "programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
            },
            {
                "encoding": "jsonParsed",
                "commitment": "confirmed"
            }
        ]
    }
    response = requests.post(HELIUS_RPC_URL, headers=headers, data=json.dumps(payload))
    if "result" in response.json():
        result = response.json()['result']['value']
        if result:
            for account in result:
                if int(account['account']['data']['parsed']['info']['tokenAmount']['amount']) > 0:
                    send_trade_to_dex(wallet_address, int(account['account']['data']['parsed']['info']['tokenAmount']['amount']), 0, account['account']['data']['parsed']['info']['mint'],SOL_MINT_ADDRESS, "", "sell", 1000000)

if __name__ == "__main__":
    import nest_asyncio
    nest_asyncio.apply()

    loop = asyncio.get_event_loop()
    loop.run_until_complete(main())
    
    # current_datetime = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S:%f")[:-3]
    # formatted_timestamp = current_datetime.strftime("%Y-%m-%d %H:%M:%S:%f")[:-3]

    # print(formatted_timestamp)
    # loop.run_until_complete(sell_all_tokens("9C6jxrBWQ5m56LLccp1ZGBy1TVBH8YHQj2ACtoxXGfrg"))
    # loop.run_until_complete(send_trade_to_dex("9C6jxrBWQ5m56LLccp1ZGBy1TVBH8YHQj2ACtoxXGfrg", 13781721330345, 0 ,  "Ep6QWUm1UxNp27kUCwbrvnpoMHFvu8yWDkNHxcuwpump",SOL_MINT_ADDRESS, "Raydium", "sell", 1000000))
    # loop.run_until_complete(send_swap_for_sniper("EYYD76pMDUyBM7zewLgkqxQ9nHZahSuG78BwZh2jpump", 13781721330345, "buy", 1000000))
    # send_trade_to_dex("9C6jxrBWQ5m56LLccp1ZGBy1TVBH8YHQj2ACtoxXGfrg", 13781721330345, 0, SOL_MINT_ADDRESS, "5eNm9kFBe3qsPGWXdn9SYovCMnA7Q1bWZkfacQqtpump", "Raydium", "buy", 0.001)
# 5eNm9kFBe3qsPGWXdn9SYovCMnA7Q1bWZkfacQqtpump
    # store_balance_into_db("9C6jxrBWQ5m56LLccp1ZGBy1TVBH8YHQj2ACtoxXGfrg")
    # update_balance("9pnDLVWmWyccy6HhZKcCiwrQEBX1UHQ5ikKPo5xrpump")
    # load_balances()