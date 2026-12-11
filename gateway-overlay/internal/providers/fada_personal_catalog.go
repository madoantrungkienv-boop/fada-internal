package providers

import "net/http"

type FadaProviderPreset struct {
	Kind  string `json:"kind"`
	Label string `json:"label"`
	Base  string `json:"-"`
}

// Personal credentials may only be sent to the fixed, upstream provider hosts.
func FadaProviderPresets() []FadaProviderPreset {
	return []FadaProviderPreset{
		{"openai", "OpenAI", "https://api.openai.com/v1"},
		{"openrouter", "OpenRouter", "https://openrouter.ai/api/v1"},
		{"anthropic_native", "Anthropic (Claude)", "https://api.anthropic.com/v1"},
		{"gemini_native", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai"},
		{"groq", "Groq", "https://api.groq.com/openai/v1"},
		{"deepseek", "DeepSeek", "https://api.deepseek.com/v1"},
		{"mistral", "Mistral AI", "https://api.mistral.ai/v1"},
		{"xai", "xAI (Grok)", "https://api.x.ai/v1"},
		{"dashscope", "DashScope (Qwen)", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"},
		{"zai", "Z.ai (GLM)", "https://api.z.ai/api/paas/v4"},
		{"moonshot", "Kimi (Moonshot API)", "https://api.moonshot.ai/v1"},
		{"cohere", "Cohere", "https://api.cohere.ai/compatibility/v1"},
		{"ollama_cloud", "Ollama Cloud", "https://ollama.com/v1"},
	}
}

func WithAnthropicHTTPClient(client *http.Client) AnthropicOption {
	return func(provider *AnthropicProvider) { provider.client = client }
}

// Cloud connections use the public Bearer-authenticated Chat Completions API.
// The native Ollama SDK signs requests with a host-local identity instead.
func (p *OpenAIProvider) WithFadaCloudCompatibility() {
	p.fadaCloudCompatibility = true
}
