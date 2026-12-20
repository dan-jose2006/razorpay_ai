"""Groq AI engine (Phase 4).

All Groq requests go through ``app.ai.groq_client``. The AI produces
evidence-grounded diagnoses with Pydantic-validated structured output and a
clearly labelled deterministic fallback. The AI never modifies payment status,
executes actions, or produces ML probabilities.
"""
