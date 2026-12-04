# Map reader requirements

1. Readings use the existing Gemini model through the server. Bedrock is not used.
2. A durable global cap limits model calls across all users and restarts.
3. The API key stays on the server in a private environment variable. It never reaches the client or logs.
4. Scope is limited to cemetery and quarry_gravel_pit. Only these classes are validated and shown.
5. Model output is validated before display. Rejected items are counted, not repaired.
6. Benchmark numbers appear only from a measured study with its real size. Until then the docs state that no benchmark exists.
