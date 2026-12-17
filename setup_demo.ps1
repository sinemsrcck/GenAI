
$env:LLM_MODEL = "gemini-3.6-flash"
$env:LLM_API_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
$env:LLM_TIMEOUT_SECONDS = "120"
$env:LLM_JSON_MODE = "1"
# Feature-based apps need more than the UI default of 900 s.
$env:PROJECT_TIMEOUT_SECONDS = "1800"

$env:LLM_API_KEY = Read-Host "Gemini API anahtarini gir"

Write-Host "Gemini demo ayarlari hazir." -ForegroundColor Green
