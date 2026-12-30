# v3-profile-editor-interactive

All Profile fields editable: model_provider, model_id, base_url, budget_usd, system_prompt, prompt_template. Model picker dropdown populated from /home/user/.hermes/models_dev_cache.json (hermes's own model catalog). Auto-save with 500ms debounce on field changes; explicit Save button stays. Inline validation (no empty model_id/system_prompt, base_url parseable URL). Copy-to-new-profile button. Live preview panel: pick a profile + an issue, see the rendered prompt with template variables substituted.
