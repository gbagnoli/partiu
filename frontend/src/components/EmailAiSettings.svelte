<script lang="ts">
  import { onMount } from 'svelte';
  import { emailAiSettingsApi, type EmailAiSettings, type EmailAiTestResult } from '../api/client';
  import { t } from '../lib/i18n';

  let settings = $state<EmailAiSettings | null>(null);
  let loading = $state(true);
  let saving = $state(false);
  let testing = $state(false);
  let error = $state('');
  let testResult = $state<EmailAiTestResult | null>(null);

  onMount(async () => {
    try { settings = await emailAiSettingsApi.get(); }
    catch { error = $t('settings.email_ai_error'); }
    finally { loading = false; }
  });

  async function setConsent(event: Event) {
    if (!settings) return;
    const target = event.currentTarget as HTMLInputElement;
    const previous = settings.consent;
    saving = true;
    error = '';
    try { settings = await emailAiSettingsApi.update(target.checked); }
    catch { target.checked = previous; error = $t('settings.email_ai_error'); }
    finally { saving = false; }
  }

  async function runTest() {
    if (!settings?.available || !settings.consent || testing) return;
    if (!window.confirm($t('settings.email_ai_test_disclosure'))) return;
    testing = true;
    error = '';
    testResult = null;
    try {
      testResult = await emailAiSettingsApi.test(true);
      settings = await emailAiSettingsApi.get();
    } catch (e) { error = (e as Error).message || $t('settings.email_ai_error'); }
    finally { testing = false; }
  }
</script>

<section class="settings-section" data-testid="email-ai-settings">
  <div class="settings-section-title">{$t('settings.email_ai_title')}</div>
  <p style="font-size:0.875rem;color:var(--text-secondary);margin-bottom:var(--space-sm)">
    {$t('settings.email_ai_desc')}
  </p>
  {#if loading}
    <p>{$t('settings.loading')}</p>
  {:else if settings}
    <dl class="email-ai-diagnostics">
      <div><dt>{$t('settings.email_ai_provider')}</dt><dd>{settings.provider ?? $t('settings.email_ai_none')}</dd></div>
      <div><dt>{$t('settings.email_ai_model')}</dt><dd>{settings.model ?? $t('settings.email_ai_none')}</dd></div>
      <div><dt>{$t('settings.email_ai_mode')}</dt><dd>{settings.mode}</dd></div>
      <div><dt>{$t('settings.email_ai_availability')}</dt><dd>{settings.available ? $t('settings.email_ai_available') : $t('settings.email_ai_unconfigured')}</dd></div>
      <div><dt>{$t('settings.email_ai_requests')}</dt><dd>{settings.calls_today} / {settings.daily_limit}</dd></div>
      <div><dt>{$t('settings.email_ai_tokens')}</dt><dd>{$t('settings.email_ai_input_tokens')}: {settings.input_tokens}; {$t('settings.email_ai_output_tokens')}: {settings.output_tokens}</dd></div>
      <div><dt>{$t('settings.email_ai_results')}</dt><dd>{$t('settings.email_ai_successes')}: {settings.successes}; {$t('settings.email_ai_failures')}: {settings.failures}</dd></div>
    </dl>
    <label style="display:flex;align-items:flex-start;gap:var(--space-sm);font-size:0.9rem;margin-top:var(--space-sm)">
      <input type="checkbox" checked={settings.consent} disabled={!settings.configured || saving} onchange={setConsent} />
      <span>{$t('settings.email_ai_consent')}</span>
    </label>
    <button class="btn btn-secondary btn-sm" style="margin-top:var(--space-sm)" disabled={!settings.available || !settings.consent || testing} onclick={runTest}>
      {testing ? $t('settings.email_ai_testing') : $t('settings.email_ai_test')}
    </button>
    {#if testResult}<p role="status">{$t('settings.email_ai_test_result', { values: { outcome: testResult.outcome, calls: testResult.calls_today, limit: testResult.daily_limit, input: testResult.input_tokens, output: testResult.output_tokens } })}</p>{/if}
  {/if}
  {#if error}<p role="alert" style="font-size:0.8rem;color:var(--danger,#dc2626)">{error}</p>{/if}
</section>

<style>
  .email-ai-diagnostics { display: grid; grid-template-columns: minmax(9rem, 0.6fr) 1fr; gap: 5px 12px; margin: 10px 0; font-size: 0.85rem; }
  .email-ai-diagnostics div { display: contents; }
  .email-ai-diagnostics dt { color: var(--text-secondary); }
  .email-ai-diagnostics dd { margin: 0; overflow-wrap: anywhere; }
</style>
