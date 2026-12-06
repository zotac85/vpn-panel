import os, urllib.parse
from google_auth_oauthlib.flow import Flow

SCOPES = ['https://www.googleapis.com/auth/drive']
CLIENT_SECRET_FILE = '/root/vpn-subscription/client_secret.json'
TOKEN_FILE = '/root/vpn-subscription/token.json'
REDIRECT_URI = 'http://localhost:8080/'

flow = Flow.from_client_secrets_file(CLIENT_SECRET_FILE, scopes=SCOPES, redirect_uri=REDIRECT_URI)
auth_url, _ = flow.authorization_url(prompt='consent', access_type='offline')

print("\n1. Открой ссылку в браузере:\n" + auth_url)
print("\n2. После того как браузер выдаст ошибку 'Не удается получить доступ к сайту' (localhost), скопируй ВЕСЬ URL из адресной строки.")
url_input = input("\nВставь скопированный URL сюда: ").strip()

query = urllib.parse.urlparse(url_input).query
code = urllib.parse.parse_qs(query).get('code', [None])[0]

if code:
    flow.fetch_token(code=code)
    with open(TOKEN_FILE, 'w') as f:
        f.write(flow.credentials.to_json())
    os.chmod(TOKEN_FILE, 0o600)
    print("✅ УСПЕХ! Файл token.json создан.")
else:
    print("❌ Ошибка: не удалось найти код в ссылке.")
