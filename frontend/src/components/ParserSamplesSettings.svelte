<script lang="ts">
  import { onMount } from "svelte";
  import { parserSamplesApi, type ParserSample } from "../api/client";
  import { t } from "../lib/i18n";

  let available = $state(false);
  let enabled = $state(false);
  let items = $state<ParserSample[]>([]);
  let filter = $state("");
  let active = $state<ParserSample | null>(null);
  let expectedText = $state("");
  let redactionsText = $state("");
  let dateShiftDays = $state(0);
  let error = $state("");
  let busy = $state(false);

  async function load(status = filter) {
    try {
      const result = await parserSamplesApi.list(status || undefined);
      available = result.available;
      enabled = result.enabled;
      items = result.items;
    } catch (e) { error = (e as Error).message; }
  }
  onMount(load);

  async function toggle() {
    busy = true;
    try { const r = await parserSamplesApi.preference(!enabled); enabled = r.enabled; }
    catch (e) { error = (e as Error).message; }
    finally { busy = false; }
  }
  async function open(id: string) {
    try {
      active = await parserSamplesApi.get(id);
      expectedText = JSON.stringify(active.expected ?? { schema_version: 1, reservations: [] }, null, 2);
      redactionsText = "";
      dateShiftDays = Number(active.metadata.date_shift_days ?? 0);
    } catch (e) { error = (e as Error).message; }
  }
  async function approve() {
    if (!active) return;
    try {
      const expected = JSON.parse(expectedText);
      await parserSamplesApi.update(active.id, expected, redactionsText.split("\n").map((s) => s.trim()).filter(Boolean), dateShiftDays);
      await load(); await open(active.id);
    } catch (e) { error = (e as Error).message; }
  }
  async function submitFile(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    try { await parserSamplesApi.submit(await file.text()); await load(); input.value = ""; }
    catch (e) { error = (e as Error).message; }
  }
  async function download(id: string) {
    try {
      const blob = await parserSamplesApi.export(id);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `parser-sample-${id}.zip`;
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (e) { error = (e as Error).message; }
  }
  async function remove(id: string) {
    if (!confirm($t("settings.parser_samples_delete_confirm"))) return;
    await parserSamplesApi.delete(id);
    if (active?.id === id) active = null;
    await load();
  }
</script>

<section class="settings-section" data-testid="parser-samples">
      <div class="settings-section-title">{$t("settings.parser_samples")}</div>
  <p style="font-size:0.875rem;color:var(--text-secondary)">{$t("settings.parser_samples_desc")}</p>
  {#if !available}
    <p>{$t("settings.parser_samples_disabled")}</p>
  {:else}
    <label class="form-label" style="display:flex;align-items:center;gap:8px">
      <input type="checkbox" checked={enabled} onchange={toggle} disabled={busy} style="width:auto" />
      {$t("settings.parser_samples_optin")}
    </label>
    <label class="form-label" for="parser-sample-upload">{$t("settings.parser_samples_upload")}</label>
    <input id="parser-sample-upload" type="file" accept=".eml,message/rfc822" onchange={submitFile} disabled={!enabled} />
  {/if}
  {#if error}<p role="alert">{error}</p>{/if}
  <div style="display:flex;gap:8px;align-items:center;margin-top:12px">
    <label for="parser-sample-filter">{$t("settings.parser_samples_filter")}</label>
    <select id="parser-sample-filter" bind:value={filter} onchange={(event) => load(event.currentTarget.value)}>
      <option value="">{$t("settings.parser_samples_all")}</option><option value="pending">{$t("settings.parser_samples_pending")}</option><option value="approved">{$t("settings.parser_samples_approved")}</option><option value="incomplete">{$t("settings.parser_samples_incomplete")}</option>
    </select>
  </div>
  {#each items as item (item.id)}
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 0;border-bottom:1px solid var(--border)">
      <button class="btn btn-secondary btn-sm" onclick={() => open(item.id)}>{item.source} · {item.metadata.booking_type ?? 'booking'} · {item.metadata.language ?? 'unknown'} · {item.status} · {new Date(item.created_at).toLocaleDateString()}</button>
      <button class="btn btn-secondary btn-sm" onclick={() => remove(item.id)}>Delete</button>
    </div>
  {/each}
  {#if active}
    <div style="margin-top:16px">
      <h3>{$t("settings.parser_samples_preview")}</h3>
      <p style="font-size:0.875rem;color:var(--text-secondary)">
        {$t("settings.parser_samples_metadata", { values: { parser: String(active.metadata.parser_version ?? 'unknown'), anonymization: String(active.metadata.anonymization_version ?? 'unknown'), outcome: String(active.metadata.native_outcome ?? 'unknown'), domain: String(active.metadata.sender_domain ?? 'unknown') } })}
      </p>
      <pre style="max-height:300px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere">{active.preview}</pre>
      <label class="form-label" for="parser-sample-expected">{$t("settings.parser_samples_expected")}</label>
      <textarea id="parser-sample-expected" bind:value={expectedText} rows="12" spellcheck="false"></textarea>
      <label class="form-label" for="parser-sample-redactions">{$t("settings.parser_samples_redactions")}</label>
      <textarea id="parser-sample-redactions" bind:value={redactionsText} rows="3"></textarea>
      <label class="form-label" for="parser-sample-date-shift">{$t("settings.parser_samples_shift")}</label>
      <input id="parser-sample-date-shift" type="number" min="-3650" max="3650" bind:value={dateShiftDays} />
      <div style="display:flex;gap:8px;margin-top:8px">
        <button class="btn btn-primary" onclick={approve} disabled={active.status === 'incomplete' || Boolean(active.metadata.incomplete)}>{$t("settings.parser_samples_approve")}</button>
        <button class="btn btn-secondary" onclick={() => download(active!.id)}>{$t("settings.parser_samples_download")}</button>
      </div>
    </div>
  {/if}
</section>
