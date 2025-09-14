from __future__ import annotations

import json
import os
import random
import re
import string
import threading
import time
from dataclasses import dataclass
from typing import Optional

import requests
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Center, Container, Horizontal
from textual.widgets import Input, Label

from capmonster_provider import CapmonsterProvider
from config_manager import load_config
from infocar import InfoCarSession
from widgets.spinner import Spinner


MAIL_TM_API = "https://api.mail.tm"


@dataclass
class TempMailbox:
	address: str
	password: str
	token: str
	id: str


def random_string(n: int = 12, alphabet: str = string.ascii_lowercase + string.digits) -> str:
	return "".join(random.choice(alphabet) for _ in range(n))


def random_password() -> str:
	letters = string.ascii_letters
	digits = string.digits
	specials = "!@#$%^&*()_-+=[{]}:,.?"
	base = [
		random.choice(string.ascii_lowercase),
		random.choice(string.ascii_uppercase),
		random.choice(digits),
		random.choice(specials),
	]
	rest = [random.choice(letters + digits + specials) for _ in range(8)]
	pwd = base + rest
	random.shuffle(pwd)
	return "".join(pwd)


def create_mailtm_account() -> TempMailbox:
	resp = requests.get(f"{MAIL_TM_API}/domains")
	resp.raise_for_status()
	
	data = resp.json()
	
	domains = data.get("hydra:member", [])
	if not domains:
		raise Exception("mail.tm: no domains available")
	
	domain = random.choice(domains)["domain"]

	address = f"{random_string(10)}@{domain}"
	password = random_string(16)

	resp = requests.post(
		f"{MAIL_TM_API}/accounts",
		json={"address": address, "password": password},
		timeout=30,
	)
	if resp.status_code not in (200, 201):
		raise Exception(f"mail.tm: account create failed {resp.status_code}: {resp.text}")

	# Obtain JWT
	resp = requests.post(
		f"{MAIL_TM_API}/token",
		json={"address": address, "password": password},
		timeout=30,
	)
	resp.raise_for_status()
	token = resp.json()["token"]

	# Get me
	resp = requests.get(
		f"{MAIL_TM_API}/me",
		headers={"Authorization": f"Bearer {token}"},
		timeout=30,
	)
	resp.raise_for_status()
	account_id = resp.json()["id"]

	return TempMailbox(address=address, password=password, token=token, id=account_id)


def poll_mail_for_activation(token: str, timeout_s: int = 180) -> Optional[str]:
	"""Poll mail.tm inbox for the activation URL and return activation UUID if found."""
	headers = {"Authorization": f"Bearer {token}"}
	deadline = time.time() + timeout_s
	url_re = re.compile(r"https://info-car\.pl/new/aktywacja/([0-9a-fA-F-]{36})")

	while time.time() < deadline:
		r = requests.get(f"{MAIL_TM_API}/messages", headers=headers, timeout=30)
		r.raise_for_status()
		msgs = r.json().get("hydra:member", [])

		for msg in msgs:
			msg_id = msg.get("id")
			if not msg_id:
				continue
			m = requests.get(f"{MAIL_TM_API}/messages/{msg_id}", headers=headers, timeout=30)
			if m.status_code != 200:
				continue
			body = m.json()
			# Body may be HTML in different fields; check text and intro
			candidates = []
			for key in ("text", "html", "intro"):
				v = body.get(key)
				if isinstance(v, str):
					candidates.append(v)
				elif isinstance(v, list):
					candidates.extend([x for x in v if isinstance(x, str)])
			joined = "\n".join(candidates)

			match = url_re.search(joined)
			if match:
				return match.group(1)

		time.sleep(4)
	return None


class AccountCreatorApp(App):
	TITLE = "Info-Car Account Generator"

	BINDINGS = [
		Binding("ctrl+c", "quit", "Quit", priority=True, show=False),
		Binding("enter", "start", "Start", priority=True, show=False),
		Binding("up", "focus_prev", show=False),
		Binding("down", "focus_next", show=False),
	]

	CSS = """
	App, Screen {
		padding: 0 !important;
		background: transparent;
		content-align: center middle;
		align: center middle;
		outline: none;
		border: none;
	}

	#main_container {
		height: auto;
		width: 60;
		border: round gray;
		padding: 1 6 1 6;
	}

	.row { width: 100%; height: auto; }
	.lbl { width: 22; color: gray; }
	.fld { padding: 0; margin: 0; height: 1; border: none; width: 100%; }
	.hidden { display: none; }

	#spinner { color: white; text-style: bold; }
	#ticker_container { height: auto; width: auto; }
	#ticker_text { padding-left: 1; text-style: bold; height: auto; width: auto; }
	#errors { text-align: center; color: red; height: auto; }
	"""

	def compose(self) -> ComposeResult:
		cfg = load_config()

		main_container = Container(
			Center(Horizontal(
				Label("Capmonster Key", classes="lbl"),
				Input(placeholder="xxxxxxxxxxxxxxxxxxxxxxxx", password=True, id="capmonster", value=cfg.capmonster_key, classes="fld"),
				classes="row",
			)),
			Center(Horizontal(
				Label("How many accounts", classes="lbl"),
				Input(placeholder="e.g. 3", id="count", value="1", classes="fld"),
				classes="row",
			)),
			Center(
				Horizontal(
					Spinner(id="spinner"),
					Label(id="ticker_text"),
					id="ticker_container",
					classes="hidden",
				)
			),
			Center(Label(id="errors")),
			id="main_container",
		)

		main_container.border_title = "Info-Car Sniper - Account Generator"
		main_container.border_subtitle = "Ctrl+c exit • ↑↓/tab navigate • Enter to start"
		yield main_container

	def on_mount(self) -> None:
		self.set_focus(self.query_one("#capmonster"))

	def action_focus_next(self) -> None:
		self.focus_next()

	def action_focus_prev(self) -> None:
		self.focus_previous()

	def on_input_submitted(self, event: Input.Submitted) -> None:
		self.action_start()

	def action_quit(self) -> None:
		# Clean exit on Ctrl+C
		self.exit()

	def action_start(self) -> None:
		ticker_text: Label = self.query_one("#ticker_text")
		ticker_container: Horizontal = self.query_one("#ticker_container")
		errors: Label = self.query_one("#errors")
		capmonster_in: Input = self.query_one("#capmonster")
		count_in: Input = self.query_one("#count")

		errors.update("")
		errors.add_class("hidden")

		cap = capmonster_in.value.strip()
		if not cap:
			errors.remove_class("hidden")
			errors.update("Capmonster Key is required")
			self.set_focus(capmonster_in)
			return

		try:
			n = int(count_in.value.strip())
			if n <= 0:
				raise ValueError()
			n = min(n, 50)
		except Exception:
			errors.remove_class("hidden")
			errors.update("Count must be a positive integer (<= 50)")
			self.set_focus(count_in)
			return

		# Check CapMonster balance
		ticker_container.remove_class("hidden")
		ticker_text.update("Checking CapMonster balance…")

		def worker():
			try:
				provider = CapmonsterProvider(cap)
				bal = provider.get_balance()
				if bal <= 0:
					raise Exception("CapMonster balance is 0. Please top up.")

				# Prepare proxies
				proxies = []
				try:
					with open("proxies.txt", "r") as f:
						proxies = [line.strip() for line in f if line.strip()]
				except Exception:
					pass

				created = 0
				for i in range(n):
					self.call_from_thread(ticker_text.update, f"[{i+1}/{n}] Creating temp mailbox…")
					mailbox = create_mailtm_account()

					# Make a random password and name
					password = random_password()
					first = "Test"
					last = "User"

					self.call_from_thread(ticker_text.update, f"[{i+1}/{n}] Registering {mailbox.address}…")
					session = InfoCarSession(cap, proxies=proxies)
					try:
						session.register(
							email=mailbox.address,
							password=password,
							first_name=first,
							surname=last,
						)
					except Exception as e:
						# Retry once with fresh token
						time.sleep(2)
						session.register(
							email=mailbox.address,
							password=password,
							first_name=first,
							surname=last,
						)

					self.call_from_thread(ticker_text.update, f"[{i+1}/{n}] Waiting for activation email…")
					activation_id = poll_mail_for_activation(mailbox.token, timeout_s=240)
					if not activation_id:
						raise Exception("Activation email not received in time")

					self.call_from_thread(ticker_text.update, f"[{i+1}/{n}] Activating account…")
					session.activate_client(activation_id)

					# Append to accounts.txt
					with open("accounts.txt", "a", encoding="utf-8") as f:
						f.write(f"{mailbox.address}:{password}\n")

					created += 1
			except Exception as e:
				def show_err():
					ticker_text.text = ""
					errors.remove_class("hidden")
					errors.update(str(e))
				self.call_from_thread(show_err)
			finally:
				self.call_from_thread(ticker_container.add_class, "hidden")

		threading.Thread(target=worker, daemon=True).start()


if __name__ == "__main__":
	AccountCreatorApp().run(inline=True)

