#!/usr/bin/env bash
# macOS/Linux equivalent of setup_demo.ps1. Run with `source setup_demo.sh`
# (not `./setup_demo.sh`) so the exported variables stay in your current shell.

export LLM_MODEL="gemini-3.6-flash"
export LLM_API_URL="https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
export LLM_TIMEOUT_SECONDS="120"
export LLM_JSON_MODE="1"
# Feature-based apps need more than the UI default of 900 s.
export PROJECT_TIMEOUT_SECONDS="1800"
# Cumulative regression cases grow every feature, and rule 12 (each case logs itself
# in) makes each one slower; scale the fixed 120 s suite budget instead of letting it
# cap out mid-run and kill the whole project (core/budgets.py, Seray's finding).
export TEST_SUITE_SECONDS_PER_CASE="10"

read -r -s -p "Gemini API anahtarini gir: " LLM_API_KEY
echo
export LLM_API_KEY

echo "Gemini demo ayarlari hazir."
