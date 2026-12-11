/** Narrow configuration guard for CR-2.2.1-GPT. Not an egress firewall. */
export function assertRuntimePolicy(env: Record<string,string|undefined>):void {
 for(const key of Object.keys(env)){
  if(/^(?:OPENAI|AZURE_OPENAI|CHATGPT)(?:_|$)/i.test(key)){
   throw new Error('Forbidden AI provider configuration');
  }
 }
}
