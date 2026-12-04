import React, { useEffect, useState } from 'react';
import { CheckCircle2, Loader2, Trash2, Volume2, X, XCircle } from 'lucide-react';
import { api } from '../api';
import type { AppSettings, CustomVoice } from '../types';

interface Props {
  open: boolean;
  settings: AppSettings;
  onClose: () => void;
  onSaved: (next: AppSettings) => void;
}

export const SettingsModal: React.FC<Props> = ({ open, settings, onClose, onSaved }) => {
  const [form, setForm] = useState<AppSettings>(settings);
  const [saving, setSaving] = useState(false);
  const [llmStatus, setLlmStatus] = useState<{ ok?: boolean; msg: string } | null>(null);
  const [ttsStatus, setTtsStatus] = useState<{ ok?: boolean; msg: string } | null>(null);
  const [testingLlm, setTestingLlm] = useState(false);
  const [testingTts, setTestingTts] = useState(false);
  const [detectingLlmModels, setDetectingLlmModels] = useState(false);
  const [detectingTtsModels, setDetectingTtsModels] = useState(false);
  const [llmAvailableModels, setLlmAvailableModels] = useState<string[]>([]);
  const [ttsAvailableModels, setTtsAvailableModels] = useState<string[]>([]);
  const [llmModelFilter, setLlmModelFilter] = useState('');
  const [ttsModelFilter, setTtsModelFilter] = useState('');
  const [customVoices, setCustomVoices] = useState<CustomVoice[]>([]);
  const [voiceQuota, setVoiceQuota] = useState<{ count: number; quota: number }>({ count: 0, quota: 200 });
  const [loadingVoices, setLoadingVoices] = useState(false);

  useEffect(() => {
    setForm(settings);
    if (open && settings.gemini_api_key) {
      loadCloudVoices();
    }
  }, [open, settings]);

  const loadCloudVoices = async () => {
    setLoadingVoices(true);
    try {
      const res = await api.listVoices();
      setCustomVoices(res.custom_voices);
      setVoiceQuota({ count: res.custom_count, quota: res.custom_quota });
    } catch {
      // ignore
    } finally {
      setLoadingVoices(false);
    }
  };

  if (!open) return null;

  const handleSave = async () => {
    setSaving(true);
    try {
      const res = await api.updateSettings(form);
      onSaved(res.settings);
      onClose();
    } catch (e: unknown) {
      alert((e as Error).message);
    } finally {
      setSaving(false);
    }
  };

  const handleTestLLM = async () => {
    setTestingLlm(true);
    setLlmStatus(null);
    try {
      const res = await api.testLLM(form);
      setLlmStatus({ ok: true, msg: `连接成功（${res.model} · ${res.latency_ms}ms）` });
    } catch (e: unknown) {
      setLlmStatus({ ok: false, msg: (e as Error).message });
    } finally {
      setTestingLlm(false);
    }
  };

  const parseModelTokens = (raw: string) =>
    (raw || '')
      .split(/[,，\r\n]+/)
      .map((s) => s.trim())
      .filter(Boolean);

  const toggleModelInField = (field: 'llm_model' | 'tts_openai_model' | 'gemini_tts_model', modelId: string) => {
    const current = parseModelTokens(form[field] || '');
    const exists = current.includes(modelId);
    const next = exists ? current.filter((m) => m !== modelId) : [...current, modelId];
    setForm({ ...form, [field]: next.join(', ') });
  };

  const handleDetectModels = async (target: 'llm' | 'tts') => {
    if (target === 'llm') {
      setDetectingLlmModels(true);
      setLlmStatus(null);
      try {
        const res = await api.listAvailableModels('llm', form);
        setLlmAvailableModels(res.models);
        setLlmModelFilter('');
        setLlmStatus({ ok: true, msg: `检测到 ${res.count} 个可用模型，点击下方标签即可加入备选列表` });
      } catch (e: unknown) {
        setLlmStatus({ ok: false, msg: `获取模型列表失败：${(e as Error).message}` });
      } finally {
        setDetectingLlmModels(false);
      }
    } else {
      setDetectingTtsModels(true);
      setTtsStatus(null);
      try {
        const res = await api.listAvailableModels('tts', form);
        setTtsAvailableModels(res.models);
        setTtsModelFilter('');
        setTtsStatus({ ok: true, msg: `检测到 ${res.count} 个可用模型，点击下方标签即可加入备选列表` });
      } catch (e: unknown) {
        setTtsStatus({ ok: false, msg: `获取模型列表失败：${(e as Error).message}` });
      } finally {
        setDetectingTtsModels(false);
      }
    }
  };

  const handleTestTTS = async () => {
    setTestingTts(true);
    setTtsStatus(null);
    try {
      const res = await api.testTTS(form);
      if (res.provider === 'openai_compatible') {
        setTtsStatus({
          ok: true,
          msg: `OpenAI 兼容 TTS 连接成功（${res.model} · ${res.latency_ms}ms · 试音音频 ${res.bytes ?? 0} 字节）`,
        });
      } else if (res.provider === 'gemini_relay') {
        setTtsStatus({
          ok: true,
          msg: `Gemini 中转站连接成功（${res.model} · ${res.latency_ms}ms · 试音音频 ${res.bytes ?? 0} 字节）`,
        });
      } else if (res.provider === 'drama3') {
        setTtsStatus({
          ok: true,
          msg: `Drama 3 Studio 连接成功（模型 ${res.model} · ${res.latency_ms}ms）`,
        });
      } else {
        setTtsStatus({
          ok: true,
          msg: `Gemini 原生连接成功（${res.model} · ${res.latency_ms}ms · 已用音色 ${res.custom_voice_count ?? 0}/${res.custom_voice_quota ?? 200}）`,
        });
        await api.updateSettings(form);
        await loadCloudVoices();
      }
    } catch (e: unknown) {
      setTtsStatus({ ok: false, msg: (e as Error).message });
    } finally {
      setTestingTts(false);
    }
  };

  const handleDeleteCloudVoice = async (id: string) => {
    if (!confirm(`确定要从 Gemini 云端删除定制音色 ${id} 吗？`)) return;
    try {
      await api.deleteVoice(id);
      await loadCloudVoices();
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/50 p-4 backdrop-blur-xs">
      <div className="flex max-h-[90vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
        <div className="flex items-center justify-between border-b border-stone-200 px-6 py-4">
          <div>
            <h2 className="text-lg font-semibold text-stone-900">设置</h2>
            <p className="text-xs text-stone-500">配置用于剧情导演的大模型，以及 Drama 3 Studio / 本地或云端 TTS 配音引擎</p>
          </div>
          <button onClick={onClose} className="rounded-lg p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto p-6">
          {/* OpenAI 兼容 LLM */}
          <section className="rounded-xl border border-stone-200 bg-stone-50/70 p-4">
            <div className="mb-3 flex items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-stone-800">1. OpenAI 兼容大模型（剧情浏览 / 选角 / 逐句导演）</h3>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleDetectModels('llm')}
                  disabled={detectingLlmModels}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-50"
                >
                  {detectingLlmModels && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  检测可用模型
                </button>
                <button
                  type="button"
                  onClick={handleTestLLM}
                  disabled={testingLlm}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-50"
                >
                  {testingLlm && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  测试连通性
                </button>
              </div>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-stone-600">API Base URL</span>
                <input
                  type="text"
                  value={form.llm_base_url}
                  onChange={(e) => setForm({ ...form, llm_base_url: e.target.value })}
                  placeholder="https://api.deepseek.com/v1"
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-stone-600">模型名称（Model，支持英文逗号分隔多个备选）</span>
                <input
                  type="text"
                  value={form.llm_model}
                  onChange={(e) => setForm({ ...form, llm_model: e.target.value })}
                  placeholder="gemini-3.8-flash, deepseek-chat, gpt-4o"
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                />
              </label>
              <label className="block text-xs sm:col-span-2">
                <span className="mb-1 block font-medium text-stone-600">API Key</span>
                <input
                  type="password"
                  value={form.llm_api_key}
                  onChange={(e) => setForm({ ...form, llm_api_key: e.target.value })}
                  placeholder="sk-..."
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-stone-600">并发线程数</span>
                <input
                  type="number"
                  min={1}
                  max={16}
                  value={form.llm_concurrency}
                  onChange={(e) => setForm({ ...form, llm_concurrency: e.target.value })}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-stone-600">JSON 输出模式</span>
                <select
                  value={form.llm_json_mode}
                  onChange={(e) => setForm({ ...form, llm_json_mode: e.target.value })}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                >
                  <option value="auto">自动兼容（优先 json_object，失败降级）</option>
                  <option value="json_object">强制 json_object</option>
                  <option value="text">纯文本解析 JSON（适配局部接口）</option>
                </select>
              </label>
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-stone-600">剧情浏览单次最大字数（自动打包多章）</span>
                <input
                  type="number"
                  min={2000}
                  max={200000}
                  step={1000}
                  value={form.llm_analyze_chunk_chars}
                  onChange={(e) => setForm({ ...form, llm_analyze_chunk_chars: e.target.value })}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-stone-600">剧本导演单次最大字数</span>
                <input
                  type="number"
                  min={1000}
                  max={20000}
                  step={500}
                  value={form.llm_direct_chunk_chars}
                  onChange={(e) => setForm({ ...form, llm_direct_chunk_chars: e.target.value })}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-stone-600">单次最大输出 Tokens</span>
                <input
                  type="number"
                  min={2048}
                  max={65536}
                  step={1024}
                  value={form.llm_max_tokens}
                  onChange={(e) => setForm({ ...form, llm_max_tokens: e.target.value })}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                />
              </label>
              <label className="block text-xs">
                <span className="mb-1 block font-medium text-stone-600">单模型失败重试次数（0=不重试）</span>
                <input
                  type="number"
                  min={0}
                  max={10}
                  step={1}
                  value={form.llm_max_retries ?? '3'}
                  onChange={(e) => setForm({ ...form, llm_max_retries: e.target.value })}
                  className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                />
              </label>
              <div className="space-y-2 sm:col-span-2">
                <label className="flex items-start gap-2 text-xs text-stone-700">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={form.llm_model_fallback !== 'false'}
                    onChange={(e) =>
                      setForm({ ...form, llm_model_fallback: e.target.checked ? 'true' : 'false' })
                    }
                  />
                  <span>
                    <strong className="font-medium text-stone-800">启用多模型失败切换</strong>
                    ：开启后在「模型名称」中用逗号填多个模型即可自动切换；关闭则仅使用第一个模型。
                  </span>
                </label>
                {form.llm_model_fallback !== 'false' && (
                  <label className="flex items-center gap-2 pl-5 text-xs">
                    <span className="font-medium text-stone-600">多模型切换模式</span>
                    <select
                      value={form.llm_fallback_mode || 'sequential'}
                      onChange={(e) => setForm({ ...form, llm_fallback_mode: e.target.value })}
                      className="rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-xs focus:border-amber-500 focus:outline-none"
                    >
                      <option value="sequential">顺序兜底（1→1→1 再切 2→2→2）</option>
                      <option value="round_robin">交替轮询（1→2→3 再 1→2→3）</option>
                    </select>
                  </label>
                )}
              </div>
            </div>
            {llmStatus && (
              <div
                className={`mt-3 flex items-center gap-1.5 text-xs ${
                  llmStatus.ok ? 'text-emerald-700' : 'text-rose-600'
                }`}
              >
                {llmStatus.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
                {llmStatus.msg}
              </div>
            )}
            {llmAvailableModels.length > 0 && (
              <div className="mt-3 rounded-lg border border-stone-200 bg-white p-2.5">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <span className="text-[11px] font-medium text-stone-600">
                    可用模型（{llmAvailableModels.length} 个，点击追加/移除备选）
                  </span>
                  {llmAvailableModels.length > 6 && (
                    <input
                      type="text"
                      value={llmModelFilter}
                      onChange={(e) => setLlmModelFilter(e.target.value)}
                      placeholder="筛选模型名..."
                      className="w-36 rounded border border-stone-300 px-2 py-0.5 text-[11px] focus:border-amber-500 focus:outline-none"
                    />
                  )}
                </div>
                <div className="flex max-h-36 flex-wrap gap-1.5 overflow-y-auto">
                  {llmAvailableModels
                    .filter((m) => !llmModelFilter.trim() || m.toLowerCase().includes(llmModelFilter.trim().toLowerCase()))
                    .map((m) => {
                      const selected = parseModelTokens(form.llm_model).includes(m);
                      return (
                        <button
                          key={m}
                          type="button"
                          onClick={() => toggleModelInField('llm_model', m)}
                          className={`rounded-md border px-2 py-0.5 text-[11px] transition ${
                            selected
                              ? 'border-amber-500 bg-amber-50 font-medium text-amber-800'
                              : 'border-stone-200 bg-stone-50 text-stone-700 hover:border-amber-300 hover:bg-amber-50/50'
                          }`}
                        >
                          {selected ? `✓ ${m}` : `+ ${m}`}
                        </button>
                      );
                    })}
                </div>
              </div>
            )}
          </section>

          {/* TTS 配音引擎（Gemini 原生 / OpenAI 兼容双模式） */}
          <section className="rounded-xl border border-stone-200 bg-stone-50/70 p-4">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-stone-800">2. TTS 配音引擎</h3>
              <div className="flex items-center gap-2">
                <div className="inline-flex flex-wrap rounded-lg border border-stone-200 bg-white p-0.5 text-xs">
                  <button
                    type="button"
                    onClick={() => setForm({ ...form, tts_provider: 'drama3' })}
                    className={`rounded-md px-2.5 py-1 font-medium transition ${
                      (form.tts_provider || 'drama3') === 'drama3'
                        ? 'bg-amber-600 text-white'
                        : 'text-stone-600 hover:text-stone-900'
                    }`}
                  >
                    Drama 3 Studio（主力）
                  </button>
                  <button
                    type="button"
                    onClick={() => setForm({ ...form, tts_provider: 'openai_compatible' })}
                    className={`rounded-md px-2.5 py-1 font-medium transition ${
                      form.tts_provider === 'openai_compatible'
                        ? 'bg-amber-600 text-white'
                        : 'text-stone-600 hover:text-stone-900'
                    }`}
                  >
                    IndexTTS / OpenAI 兼容
                  </button>
                  <button
                    type="button"
                    onClick={() => setForm({ ...form, tts_provider: 'gemini_relay' })}
                    className={`rounded-md px-2.5 py-1 font-medium transition ${
                      form.tts_provider === 'gemini_relay'
                        ? 'bg-amber-600 text-white'
                        : 'text-stone-600 hover:text-stone-900'
                    }`}
                  >
                    Gemini 中转
                  </button>
                  <button
                    type="button"
                    onClick={() => setForm({ ...form, tts_provider: 'gemini_native' })}
                    className={`rounded-md px-2.5 py-1 font-medium transition ${
                      form.tts_provider === 'gemini_native'
                        ? 'bg-amber-600 text-white'
                        : 'text-stone-600 hover:text-stone-900'
                    }`}
                  >
                    Gemini 原生
                  </button>
                </div>
                <button
                  type="button"
                  onClick={() => handleDetectModels('tts')}
                  disabled={detectingTtsModels}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-50"
                >
                  {detectingTtsModels && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  检测可用模型
                </button>
                <button
                  type="button"
                  onClick={handleTestTTS}
                  disabled={testingTts}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-stone-300 bg-white px-3 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-50"
                >
                  {testingTts && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  测试连通性
                </button>
              </div>
            </div>

            {form.tts_provider === 'drama3' ? (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-900 sm:col-span-2">
                  已集成 <code className="font-mono">drama3-studio</code>。请先运行项目根目录的 <code className="font-mono">start_drama3.bat</code>，并在 <code className="font-mono">http://127.0.0.1:8879/</code> 的 Settings 中下载并选中模型权重（如 INT4 / FP8）。支持直接复用 <code className="font-mono">index-tts/voices</code> 音色，也支持根据角色描述自动 Voice Design。
                </div>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">Drama 3 Studio 地址</span>
                  <input
                    type="text"
                    value={form.drama3_base_url || 'http://127.0.0.1:8879'}
                    onChange={(e) => setForm({ ...form, drama3_base_url: e.target.value })}
                    placeholder="http://127.0.0.1:8879"
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">合成并发数（本地建议 1）</span>
                  <input
                    type="number"
                    min={1}
                    max={4}
                    value={form.gemini_tts_concurrency}
                    onChange={(e) => setForm({ ...form, gemini_tts_concurrency: e.target.value })}
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="block text-xs sm:col-span-2">
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <span className="font-medium text-stone-600">Drama 3 / 本地参考音色库（英文逗号分隔）</span>
                    <button
                      type="button"
                      onClick={async () => {
                        setTtsStatus(null);
                        try {
                          const res = await api.listRemoteVoices(form);
                          setForm({ ...form, tts_openai_voices: res.voices.join(',') });
                          setTtsStatus({ ok: true, msg: `已同步 ${res.count} 个 Drama 3 / 本地参考音色，记得点击「保存配置」` });
                        } catch (e: unknown) {
                          setTtsStatus({ ok: false, msg: `同步音色失败：${(e as Error).message}` });
                        }
                      }}
                      className="rounded border border-stone-300 bg-white px-2 py-0.5 text-[11px] font-medium text-stone-700 hover:bg-stone-100"
                    >
                      从 Drama 3 / 本地同步音色
                    </button>
                  </div>
                  <input
                    type="text"
                    value={form.tts_openai_voices}
                    onChange={(e) => setForm({ ...form, tts_openai_voices: e.target.value })}
                    placeholder="点击右上角按钮自动同步 Drama 3 音色库与本地 193 个参考音色"
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="flex items-center gap-2 text-xs text-stone-700 sm:col-span-2">
                  <input
                    type="checkbox"
                    checked={form.drama3_multi_speaker === 'true'}
                    onChange={(e) =>
                      setForm({ ...form, drama3_multi_speaker: e.target.checked ? 'true' : 'false' })
                    }
                    className="rounded border-stone-300 text-amber-600"
                  />
                  <span>
                    启用多角色打包对话（Scene Joint，默认关闭；开启后将相邻 2~3 个角色合并生成，但显存占用较高且单批耗时较长）
                  </span>
                </label>
              </div>
            ) : form.tts_provider === 'openai_compatible' ? (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-900 sm:col-span-2">
                  <span>本地部署了 IndexTTS-2.5（index-tts 目录）？可一键填入本地接口参数：</span>
                  <button
                    type="button"
                    onClick={() =>
                      setForm({
                        ...form,
                        tts_openai_base_url: 'http://127.0.0.1:7861/v1',
                        tts_openai_model: 'indextts-2.5',
                        tts_openai_api_key: form.tts_openai_api_key || 'local-indextts',
                        tts_openai_endpoint: 'speech',
                        tts_openai_response_format: 'wav',
                        gemini_tts_concurrency: '1',
                      })
                    }
                    className="rounded-md bg-amber-600 px-2.5 py-1 font-medium text-white hover:bg-amber-700"
                  >
                    一键填入本地 IndexTTS-2.5
                  </button>
                </div>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">TTS Base URL</span>
                  <input
                    type="text"
                    value={form.tts_openai_base_url}
                    onChange={(e) => setForm({ ...form, tts_openai_base_url: e.target.value })}
                    placeholder="https://your-relay.com/v1"
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">TTS 模型名（支持英文逗号分隔多个备选）</span>
                  <input
                    type="text"
                    value={form.tts_openai_model}
                    onChange={(e) => setForm({ ...form, tts_openai_model: e.target.value })}
                    placeholder="gemini-3.8-flash-tts, gemini-3.8-flash-lite-tts"
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="block text-xs sm:col-span-2">
                  <span className="mb-1 block font-medium text-stone-600">TTS API Key</span>
                  <input
                    type="password"
                    value={form.tts_openai_api_key}
                    onChange={(e) => setForm({ ...form, tts_openai_api_key: e.target.value })}
                    placeholder="sk-..."
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">接口端点风格</span>
                  <select
                    value={form.tts_openai_endpoint}
                    onChange={(e) => setForm({ ...form, tts_openai_endpoint: e.target.value })}
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  >
                    <option value="speech">标准语音端点 (/audio/speech)</option>
                    <option value="chat_audio">Chat Audio 端点 (/chat/completions)</option>
                  </select>
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">返回音频格式（自动转 WAV）</span>
                  <select
                    value={form.tts_openai_response_format}
                    onChange={(e) => setForm({ ...form, tts_openai_response_format: e.target.value })}
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  >
                    <option value="wav">wav（推荐）</option>
                    <option value="mp3">mp3（自动转码 24kHz WAV）</option>
                    <option value="pcm">pcm（24kHz 16-bit PCM）</option>
                  </select>
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">合成并发数</span>
                  <input
                    type="number"
                    min={1}
                    max={12}
                    value={form.gemini_tts_concurrency}
                    onChange={(e) => setForm({ ...form, gemini_tts_concurrency: e.target.value })}
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="flex items-center gap-2 text-xs text-stone-700 sm:col-span-2">
                  <input
                    type="checkbox"
                    checked={form.tts_multi_speaker !== 'false'}
                    onChange={(e) =>
                      setForm({ ...form, tts_multi_speaker: e.target.checked ? 'true' : 'false' })
                    }
                  />
                  <span>
                    启用多角色打包对话（Multi-Speaker，单次请求合成多句双角色交替对话，可大幅减少 TTS 请求数；若中转站不支持将自动回退单句合成）
                  </span>
                </label>
                <label className="block text-xs sm:col-span-2">
                  <div className="mb-1 flex items-center justify-between gap-2">
                    <span className="font-medium text-stone-600">自定义音色列表（英文逗号分隔，可选）</span>
                    <button
                      type="button"
                      onClick={async () => {
                        setTtsStatus(null);
                        try {
                          const res = await api.listRemoteVoices(form);
                          setForm({ ...form, tts_openai_voices: res.voices.join(',') });
                          setTtsStatus({ ok: true, msg: `已同步 ${res.count} 个本地/接口音色，记得点击「保存配置」` });
                        } catch (e: unknown) {
                          setTtsStatus({ ok: false, msg: `同步音色失败：${(e as Error).message}` });
                        }
                      }}
                      className="rounded border border-stone-300 bg-white px-2 py-0.5 text-[11px] font-medium text-stone-700 hover:bg-stone-100"
                    >
                      从接口同步音色
                    </button>
                  </div>
                  <input
                    type="text"
                    value={form.tts_openai_voices}
                    onChange={(e) => setForm({ ...form, tts_openai_voices: e.target.value })}
                    placeholder="如：Charon,Kore,alloy,nova 或点击右上角同步本地音色"
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <div className="flex flex-wrap gap-4 pt-1 text-xs text-stone-700 sm:col-span-2">
                  <label className="flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={form.tts_openai_send_instructions !== 'false'}
                      onChange={(e) =>
                        setForm({ ...form, tts_openai_send_instructions: e.target.checked ? 'true' : 'false' })
                      }
                      className="rounded border-stone-300 text-amber-600"
                    />
                    传递导演读法到 instructions 字段（不支持时自动降级）
                  </label>
                  <label className="flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={form.tts_openai_keep_inline_tags !== 'false'}
                      onChange={(e) =>
                        setForm({ ...form, tts_openai_keep_inline_tags: e.target.checked ? 'true' : 'false' })
                      }
                      className="rounded border-stone-300 text-amber-600"
                    />
                    保留行内 &lt;sigh&gt;/&lt;laugh&gt; 标签（非 Gemini 后端建议关闭）
                  </label>
                </div>
              </div>
            ) : form.tts_provider === 'gemini_relay' ? (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-900 sm:col-span-2">
                  通过 <code className="font-mono">/v1beta/models/&#123;model&#125;:generateContent</code> 透传调用（兼容 New API 等中转站），支持 30 个 Gemini Studio 音色及 <code className="font-mono">&lt;sigh&gt;/&lt;laugh&gt;/&lt;whispers&gt;</code> 行内表演标签。
                </div>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">中转站 Base URL（带不带 /v1 均可）</span>
                  <input
                    type="text"
                    value={form.gemini_base_url || form.tts_openai_base_url}
                    onChange={(e) => setForm({ ...form, gemini_base_url: e.target.value })}
                    placeholder="https://api.huang-api.tech"
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">TTS 模型名（支持英文逗号分隔多个备选）</span>
                  <input
                    type="text"
                    value={form.gemini_tts_model}
                    onChange={(e) => setForm({ ...form, gemini_tts_model: e.target.value })}
                    placeholder="gemini-3.8-flash-tts, gemini-3.8-flash-lite-tts"
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="block text-xs sm:col-span-2">
                  <span className="mb-1 block font-medium text-stone-600">中转站 API Key</span>
                  <input
                    type="password"
                    value={form.gemini_api_key || form.tts_openai_api_key}
                    onChange={(e) => setForm({ ...form, gemini_api_key: e.target.value })}
                    placeholder="sk-..."
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">合成并发数</span>
                  <input
                    type="number"
                    min={1}
                    max={12}
                    value={form.gemini_tts_concurrency}
                    onChange={(e) => setForm({ ...form, gemini_tts_concurrency: e.target.value })}
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="flex items-center gap-2 text-xs text-stone-700 sm:col-span-2">
                  <input
                    type="checkbox"
                    checked={form.tts_multi_speaker !== 'false'}
                    onChange={(e) =>
                      setForm({ ...form, tts_multi_speaker: e.target.checked ? 'true' : 'false' })
                    }
                  />
                  <span>
                    启用多角色打包对话（Multi-Speaker，单次请求合成多句双角色交替对话，可大幅减少 TTS 请求数；若中转站不支持将自动回退单句合成）
                  </span>
                </label>
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="block text-xs sm:col-span-2">
                  <span className="mb-1 block font-medium text-stone-600">Gemini API Key</span>
                  <input
                    type="password"
                    value={form.gemini_api_key}
                    onChange={(e) => setForm({ ...form, gemini_api_key: e.target.value })}
                    placeholder="AIza..."
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">TTS 模型</span>
                  <select
                    value={form.gemini_tts_model}
                    onChange={(e) => setForm({ ...form, gemini_tts_model: e.target.value })}
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  >
                    <option value="gemini-3.8-flash-tts">gemini-3.8-flash-tts（高表现力首选）</option>
                    <option value="gemini-3.8-flash-lite-tts">gemini-3.8-flash-lite-tts（高速高性价比）</option>
                  </select>
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">合成并发数</span>
                  <input
                    type="number"
                    min={1}
                    max={12}
                    value={form.gemini_tts_concurrency}
                    onChange={(e) => setForm({ ...form, gemini_tts_concurrency: e.target.value })}
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
                <label className="flex items-center gap-2 text-xs text-stone-700 sm:col-span-2">
                  <input
                    type="checkbox"
                    checked={form.tts_multi_speaker !== 'false'}
                    onChange={(e) =>
                      setForm({ ...form, tts_multi_speaker: e.target.checked ? 'true' : 'false' })
                    }
                  />
                  <span>
                    启用多角色打包对话（Multi-Speaker，单次请求合成多句双角色交替对话，可大幅减少 TTS 请求数；若中转站不支持将自动回退单句合成）
                  </span>
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">Voice Design 主语言代码</span>
                  <select
                    value={form.gemini_language_code}
                    onChange={(e) => setForm({ ...form, gemini_language_code: e.target.value })}
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  >
                    <option value="zh-CN">zh-CN（简体普通话）</option>
                    <option value="zh-TW">zh-TW（繁体国语）</option>
                    <option value="yue-HK">yue-HK（粤语）</option>
                  </select>
                </label>
                <label className="block text-xs">
                  <span className="mb-1 block font-medium text-stone-600">自定义代理 Base URL（可选）</span>
                  <input
                    type="text"
                    value={form.gemini_base_url}
                    onChange={(e) => setForm({ ...form, gemini_base_url: e.target.value })}
                    placeholder="留空则直连官方端点"
                    className="w-full rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
                  />
                </label>
              </div>
            )}

            {/* 通用表演与音效控制（Drama 3 与 IndexTTS 均适用） */}
            <div className="mt-4 space-y-2 rounded-lg border border-stone-200 bg-white/80 p-3">
              <div className="text-xs font-semibold text-stone-700">表演强度与心理独白音效（适配 Drama 3 / IndexTTS）</div>
              <label className="flex items-start gap-2 text-xs text-stone-700">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={form.emotion_intensity_enabled !== 'false'}
                  onChange={(e) =>
                    setForm({ ...form, emotion_intensity_enabled: e.target.checked ? 'true' : 'false' })
                  }
                />
                <span>
                  <strong className="font-medium text-stone-800">启用按句分级情绪控制（自然 / 适度 / 激烈）</strong>
                  ：按每句标定的强度动态调节 Drama 3 温度与指令、IndexTTS 情感权重（<code className="rounded bg-stone-100 px-1">emo_alpha</code>）。关闭则全书按「自然克制」统一合成，音色最稳。
                </span>
              </label>
              <label className="flex items-start gap-2 text-xs text-stone-700">
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={form.thought_sfx_enabled !== 'false'}
                  onChange={(e) =>
                    setForm({ ...form, thought_sfx_enabled: e.target.checked ? 'true' : 'false' })
                  }
                />
                <span>
                  <strong className="font-medium text-stone-800">启用角色心理独白音效（💭 心理）</strong>
                  ：在试听和导出时自动为心理活动台词叠加轻度广播剧内心空间混响（无损后处理，开关无需重录 TTS）。
                </span>
              </label>
              <div className="border-t border-stone-200/80 pt-2">
                <label className="flex items-start gap-2 text-xs text-stone-700">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={form.voice_qc_enabled !== 'false'}
                    onChange={(e) =>
                      setForm({ ...form, voice_qc_enabled: e.target.checked ? 'true' : 'false' })
                    }
                  />
                  <span>
                    <strong className="font-medium text-stone-800">启用声纹相似度自动质检 + 漂移强锁重录（CAM++ CPU，0 显存）</strong>
                    ：每句合成后自动与参考音频比对声纹相似度；低于阈值时自动换 Seed 并阶梯降温/降情绪/拆短句补录，择优保留最像的一版。
                  </span>
                </label>
                {form.voice_qc_enabled !== 'false' && (
                  <div className="mt-2 grid grid-cols-1 gap-2 pl-5 sm:grid-cols-2">
                    <label className="block text-xs">
                      <span className="mb-1 block font-medium text-stone-600">声纹相似度阈值（推荐 0.65，范围 0.50~0.85）</span>
                      <input
                        type="number"
                        min={0.3}
                        max={0.95}
                        step={0.01}
                        value={form.voice_qc_threshold ?? '0.65'}
                        onChange={(e) => setForm({ ...form, voice_qc_threshold: e.target.value })}
                        className="w-full rounded-lg border border-stone-300 bg-white px-2.5 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
                      />
                    </label>
                    <label className="block text-xs">
                      <span className="mb-1 block font-medium text-stone-600">漂移最大补录次数（0~3，推荐 2）</span>
                      <input
                        type="number"
                        min={0}
                        max={3}
                        step={1}
                        value={form.voice_qc_max_retries ?? '2'}
                        onChange={(e) => setForm({ ...form, voice_qc_max_retries: e.target.value })}
                        className="w-full rounded-lg border border-stone-300 bg-white px-2.5 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
                      />
                    </label>
                  </div>
                )}
              </div>
            </div>

            {ttsStatus && (
              <div
                className={`mt-3 flex items-center gap-1.5 text-xs ${
                  ttsStatus.ok ? 'text-emerald-700' : 'text-rose-600'
                }`}
              >
                {ttsStatus.ok ? <CheckCircle2 className="h-4 w-4" /> : <XCircle className="h-4 w-4" />}
                {ttsStatus.msg}
              </div>
            )}
            {ttsAvailableModels.length > 0 && (
              <div className="mt-3 rounded-lg border border-stone-200 bg-white p-2.5">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <span className="text-[11px] font-medium text-stone-600">
                    可用模型（{ttsAvailableModels.length} 个，点击追加/移除备选）
                  </span>
                  {ttsAvailableModels.length > 6 && (
                    <input
                      type="text"
                      value={ttsModelFilter}
                      onChange={(e) => setTtsModelFilter(e.target.value)}
                      placeholder="筛选模型名（如 tts）..."
                      className="w-44 rounded border border-stone-300 px-2 py-0.5 text-[11px] focus:border-amber-500 focus:outline-none"
                    />
                  )}
                </div>
                <div className="flex max-h-36 flex-wrap gap-1.5 overflow-y-auto">
                  {ttsAvailableModels
                    .filter((m) => !ttsModelFilter.trim() || m.toLowerCase().includes(ttsModelFilter.trim().toLowerCase()))
                    .map((m) => {
                      const targetField =
                        form.tts_provider === 'openai_compatible' ? 'tts_openai_model' : 'gemini_tts_model';
                      const selected = parseModelTokens(form[targetField] || '').includes(m);
                      return (
                        <button
                          key={m}
                          type="button"
                          onClick={() => {
                            if ((form.tts_provider || 'gemini_native') === 'gemini_native') {
                              setForm({ ...form, gemini_tts_model: m });
                            } else {
                              toggleModelInField(targetField, m);
                            }
                          }}
                          className={`rounded-md border px-2 py-0.5 text-[11px] transition ${
                            selected
                              ? 'border-amber-500 bg-amber-50 font-medium text-amber-800'
                              : 'border-stone-200 bg-stone-50 text-stone-700 hover:border-amber-300 hover:bg-amber-50/50'
                          }`}
                        >
                          {selected ? `✓ ${m}` : `+ ${m}`}
                        </button>
                      );
                    })}
                </div>
              </div>
            )}
          </section>

          {/* 云端定制音色配额管理（仅 Gemini 原生模式） */}
          {(form.tts_provider || 'drama3') === 'gemini_native' && (
          <section className="rounded-xl border border-stone-200 p-4">
            <div className="mb-2 flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Volume2 className="h-4 w-4 text-amber-600" />
                <h3 className="text-sm font-semibold text-stone-800">
                  Gemini 云端定制音色配额（{voiceQuota.count} / {voiceQuota.quota}）
                </h3>
              </div>
              <button
                onClick={loadCloudVoices}
                disabled={loadingVoices}
                className="text-xs text-amber-700 hover:underline disabled:opacity-50"
              >
                {loadingVoices ? '刷新中...' : '刷新列表'}
              </button>
            </div>
            <p className="mb-3 text-xs text-stone-500">
              每个项目最多保存 200 个定制音色（1 年有效）。龙套角色会自动复用通用原型，必要时可在此清理旧书音色。
            </p>
            {customVoices.length === 0 ? (
              <div className="rounded-lg bg-stone-50 py-4 text-center text-xs text-stone-400">
                暂无云端定制音色，或尚未配置 Gemini API Key
              </div>
            ) : (
              <div className="max-h-40 space-y-1.5 overflow-y-auto pr-1">
                {customVoices.map((v) => (
                  <div
                    key={v.id}
                    className="flex items-center justify-between rounded-lg border border-stone-100 bg-stone-50 px-3 py-1.5 text-xs"
                  >
                    <div className="truncate">
                      <span className="font-medium text-stone-800">{v.display_name || '未命名'}</span>
                      <span className="ml-2 text-stone-400">{v.gender} · {v.language_code}</span>
                      <span className="ml-2 font-mono text-[11px] text-stone-400">{v.id}</span>
                    </div>
                    <button
                      onClick={() => handleDeleteCloudVoice(v.id)}
                      className="rounded p-1 text-stone-400 hover:bg-rose-50 hover:text-rose-600"
                      title="删除此云端音色"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </section>
          )}
        </div>

        <div className="flex items-center justify-end gap-3 border-t border-stone-200 px-6 py-4">
          <button
            onClick={onClose}
            className="rounded-lg px-4 py-2 text-sm text-stone-600 hover:bg-stone-100"
          >
            取消
          </button>
          <button
            onClick={handleSave}
            disabled={saving}
            className="inline-flex items-center gap-2 rounded-lg bg-amber-600 px-5 py-2 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-50"
          >
            {saving && <Loader2 className="h-4 w-4 animate-spin" />}
            保存配置
          </button>
        </div>
      </div>
    </div>
  );
};
