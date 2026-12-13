import os
import smtplib
import socket
import time
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from urllib.parse import quote

# SMTP configuration from environment
SMTP_HOST = os.environ.get('SMTP_HOST', '').strip()
SMTP_PORT = int(os.environ.get('SMTP_PORT', '587'))
SMTP_USER = os.environ.get('SMTP_USER', '')
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD', '')

# Global flag for SMTP availability
smtp_available = True

# Initialize maillog.txt for fallback (empty SMTP_HOST or 'file://' mode)
MAILLOG_PATH = './maillog.txt'
if not SMTP_HOST or SMTP_HOST == 'file://':
    smtp_available = False
    # Ensure maillog exists and is writable
    try:
        if not os.path.exists(MAILLOG_PATH):
            with open(MAILLOG_PATH, 'w', encoding='utf-8') as f:
                f.write('# Mail log - activation links only\n')
    except OSError:
        pass  # Best-effort; skip if cannot write

def test_smtp_connect():
    """Test SMTP connectivity at startup. Returns True if connected successfully."""
    global smtp_available
    if not SMTP_HOST or SMTP_HOST == 'file://':
        smtp_available = False
        return False
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=5) as server:
            server.ehlo()
            # Optional: starttls if supported
            if server.has_extn('STARTTLS'):
                server.starttls()
                server.ehlo()
        smtp_available = True
        return True
    except (socket.timeout, socket.error, smtplib.SMTPConnectError, OSError):
        smtp_available = False
        return False


def send_activation_email(email, token):
    """Send activation email via SMTP or fallback to file log."""
    base_url = os.getenv("PUBLIC_URL") or f"http://127.0.0.1:{os.getenv('PORT', '8000')}"
    if not smtp_available:
        # Fallback: write to maillog.txt
        try:
            # In production, this should be configurable via HOST env
            activate_url = f'{base_url}/activate?token={quote(token)}'
            timestamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            log_entry = f'[{timestamp}] EMAIL: {email}\nTOKEN_URL: {activate_url}\n---\n'
            with open(MAILLOG_PATH, 'a', encoding='utf-8') as f:
                f.write(log_entry)
        except Exception:
            pass  # Silently ignore write failures
        return False

    # Try real SMTP
    try:
        msg = MIMEMultipart('alternative')
        msg['Subject'] = '请激活您的二手交易平台账户'
        msg['From'] = SMTP_USER or 'no-reply@example.com'
        msg['To'] = email

        text = f"请点击以下链接激活账户：\n{base_url}/activate?token={token}"
        html = f"<p>请点击以下链接激活账户：</p><p><a href=\"{base_url}/activate?token={quote(token)}\">{base_url}/activate?token={quote(token)}</a></p>"

        part1 = MIMEText(text, 'plain', 'utf-8')
        part2 = MIMEText(html, 'html', 'utf-8')
        msg.attach(part1)
        msg.attach(part2)

        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=10) as server:
            server.ehlo()
            if server.has_extn('STARTTLS'):
                server.starttls()
                server.ehlo()
            if SMTP_USER and SMTP_PASSWORD:
                server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
        return True
    except Exception:
        # On any SMTP failure, fall back to file log
        try:
            activate_url = f'{base_url}/activate?token={quote(token)}'
            timestamp = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            log_entry = f'[{timestamp}] EMAIL: {email}\nTOKEN_URL: {activate_url}\n---\n'
            with open(MAILLOG_PATH, 'a', encoding='utf-8') as f:
                f.write(log_entry)
        except Exception:
            pass
        return False
