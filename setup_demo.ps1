
$env:LLM_MODEL = "gemini-3.6-flash"
$env:LLM_API_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
$env:LLM_TIMEOUT_SECONDS = "120"
$env:LLM_JSON_MODE = "1"
# Feature-based apps need more than the UI default of 900 s.
$env:PROJECT_TIMEOUT_SECONDS = "1800"
# Cumulative regression cases grow every feature, and rule 12 (each case logs itself
# in) makes each one slower; scale the fixed 120 s suite budget instead of letting it
# cap out mid-run and kill the whole project (core/budgets.py, Seray's finding).
$env:TEST_SUITE_SECONDS_PER_CASE = "10"

$env:LLM_API_KEY = Read-Host "Gemini API anahtarini gir"

Write-Host "Gemini demo ayarlari hazir." -ForegroundColor Green
