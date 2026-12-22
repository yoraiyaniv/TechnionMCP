import argparse
import webbrowser

from . import auth, client
from .cheesefork import auth as cf_auth


def login() -> None:
    site = input("Moodle site URL (e.g. https://moodle.example.ac.il): ").strip().rstrip("/")
    cfg = client.public_config(site)
    print(f"Site: {cfg.get('sitename')}  login type: {cfg.get('typeoflogin')}")
    passport = auth.new_passport()
    url = auth.launch_url(site, passport)
    print(f"\nOpening your browser. Complete the SSO login:\n{url}\n")
    webbrowser.open(url)
    print(
        "After login the browser tries to open a `moodlemobile://token=...` link and shows "
        "an error or prompt. Copy that full link (from the address bar or the browser "
        "dev tools network tab) and paste it here."
    )
    creds = auth.decode_callback(input("Callback URL: "), site, passport)
    info = client.call(site, creds.token, "core_webservice_get_site_info")
    auth.save_credentials(creds)
    print(f"Logged in as {info.get('fullname')}. Saved to {auth.CREDENTIALS_PATH}")


def cheesefork_login() -> None:
    import getpass

    email = input("CheeseFork email (leave empty to sign in with Google in the browser): ").strip()
    if email:
        creds = cf_auth.login_with_password(email, getpass.getpass("Password: "))
    else:
        creds = cf_auth.login_with_browser()
    cf_auth.save_credentials(creds)
    print(f"Logged in to CheeseFork. Saved to {cf_auth.CREDENTIALS_PATH}")


def serve() -> None:
    from .server import mcp

    mcp.run()


def main() -> None:
    parser = argparse.ArgumentParser(prog="technion-mcp")
    parser.add_argument("command", choices=["login", "cheesefork-login", "serve"])
    {"login": login, "cheesefork-login": cheesefork_login, "serve": serve}[parser.parse_args().command]()
