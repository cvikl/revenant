# Map reader design

- Server calls Gemini with a versioned prompt. Each reading stores model, prompt version and read timestamp.
- Global cap uses a durable store (for example a database row with an atomic counter), not process memory.
- Cap exhaustion returns an unresolved state with the reason, not an empty result.
- Validation checks: allowed class, finite box in 0..1 with min below max, label string or null, uncertainty low, medium or high.
- Errors, truncation and invalid JSON are unresolved, never "no supported detection".
- Saved readings are labelled "saved" with timestamp. Live readings are labelled "live".
