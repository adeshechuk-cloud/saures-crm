/** Fail closed when transport wiring has not been approved for the CRM runtime. */
export function assertRuntimePolicy(env: Record<string, string | undefined>): void {
  for (const key of Object.keys(env)) {
    if (/^(?:OPENAI|AZURE_OPENAI|CHATGPT)(?:_|$)/i.test(key)) {
      throw new Error('Forbidden AI provider configuration');
    }
    if (/^(?:SAURES_)?(?:N8N|GENERIC_HTTP)(?:_|$)/i.test(key)) {
      throw new Error('Unapproved integration transport');
    }
    if (/^SAURES_(?:MAIL|SMTP|IMAP|TELEGRAM|MAX|WESTCALL|SPEECHKIT|BOT)_ENABLED$/i.test(key) &&
        env[key] !== undefined && env[key] !== '0') {
      throw new Error('Live communication transport is disabled');
    }
  }
  if (env.SAURES_OLLAMA_ENABLED !== undefined && env.SAURES_OLLAMA_ENABLED !== '0') {
    throw new Error('Model transport is disabled until runtime isolation is verified');
  }
}
