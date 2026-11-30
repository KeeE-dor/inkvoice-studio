import React, { useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  GitMerge,
  Loader2,
  Mic,
  Play,
  Plus,
  Sparkles,
  Trash2,
  Users,
  Wand2,
} from 'lucide-react';
import { api } from '../api';
import type { Chapter, Character, JobStatus, PlayTrack, PrebuiltVoice, Project } from '../types';
import { computeNextSelection } from '../utils/selection';

interface Props {
  project: Project;
  chapters: Chapter[];
  characters: Character[];
  prebuiltVoices: PrebuiltVoice[];
  openaiVoices: PrebuiltVoice[];
  drama3Voices?: { id: string; name: string }[];
  indexttsVoices?: { id: string; name: string }[];
  ttsProvider: string;
  customVoicePool: string[];
  onRefreshAll: () => Promise<void>;
  onTrackJob: (job: JobStatus, onDone?: () => void) => void;
  onPlayAudio: (track: PlayTrack) => void;
  onGoNextStep: () => void;
}

const TIER_META: Record<string, { label: string; cls: string }> = {
  narrator: { label: '旁白', cls: 'bg-stone-800 text-white' },
  major: { label: '主角', cls: 'bg-amber-100 text-amber-800 border border-amber-300' },
  supporting: { label: '常驻配角', cls: 'bg-sky-100 text-sky-800 border border-sky-200' },
  minor: { label: '龙套池', cls: 'bg-stone-100 text-stone-600 border border-stone-200' },
};

export const CastStudio: React.FC<Props> = ({
  project,
  chapters,
  characters,
  prebuiltVoices,
  openaiVoices,
  drama3Voices = [],
  indexttsVoices = [],
  ttsProvider,
  customVoicePool,
  onRefreshAll,
  onTrackJob,
  onPlayAudio,
  onGoNextStep,
}) => {
  const isOpenAITTS = ttsProvider === 'openai_compatible';
  const isNativeGemini = ttsProvider === 'gemini_native' || ttsProvider === 'drama3' || !ttsProvider;
  const [forceAnalyze, setForceAnalyze] = useState(false);
  const [analyzeLimit, setAnalyzeLimit] = useState<number>(chapters.length > 30 ? 3 : 0);
  const [customChapterIds, setCustomChapterIds] = useState<string[]>([]);
  const [lastAnchorIdx, setLastAnchorIdx] = useState<number | null>(null);
  const [rangeInput, setRangeInput] = useState('1-5');
  const [showSynopses, setShowSynopses] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [designingId, setDesigningId] = useState<string | null>(null);
  const [auditioningId, setAuditioningId] = useState<string | null>(null);
  const [auditionTexts, setAuditionTexts] = useState<Record<string, string>>({});
  const [showAddModal, setShowAddModal] = useState(false);
  const [autoAssigning, setAutoAssigning] = useState(false);
  const [newName, setNewName] = useState('');
  const [newGender, setNewGender] = useState<'male' | 'female' | 'neutral'>('male');

  const analyzedCount = chapters.filter((c) => c.analysis_status === 'done').length;

  const handleAnalyze = async () => {
    try {
      let targetIds: string[] | undefined;
      if (analyzeLimit === -1) {
        if (customChapterIds.length === 0) {
          alert('请先在下方勾选至少一个要分析的章节');
          return;
        }
        targetIds = customChapterIds;
      } else if (analyzeLimit > 0) {
        targetIds = chapters.slice(0, analyzeLimit).map((c) => c.id);
      }
      const res = await api.startAnalyze(project.id, forceAnalyze, targetIds);
      onTrackJob(res.job, onRefreshAll);
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  const applyChapterRange = () => {
    const m = rangeInput.trim().match(/^(\d+)\s*[-~到至]\s*(\d+)$/);
    if (!m) {
      alert('请输入类似 1-5 的章节序号范围');
      return;
    }
    const start = Number(m[1]);
    const end = Number(m[2]);
    const ids = chapters
      .filter((c) => c.chapter_index >= Math.min(start, end) && c.chapter_index <= Math.max(start, end))
      .map((c) => c.id);
    setCustomChapterIds((prev) => Array.from(new Set([...prev, ...ids])));
  };

  const handleDesignAll = async () => {
    try {
      const res = await api.designAllVoices(project.id);
      onTrackJob(res.job, onRefreshAll);
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  const handleDesignOne = async (ch: Character) => {
    setDesigningId(ch.id);
    try {
      await api.designVoice(ch.id, {
        prompt: ch.voice_prompt,
        gender: ch.gender,
        display_name: ch.canonical_name,
      });
      await onRefreshAll();
    } catch (e: unknown) {
      alert((e as Error).message);
    } finally {
      setDesigningId(null);
    }
  };

  const handleAudition = async (ch: Character) => {
    const txt =
      auditionTexts[ch.id] ||
      `你好，我是${ch.canonical_name}。这一路走来，真是世事难料啊。`;
    setAuditioningId(ch.id);
    try {
      const res = await api.auditionCharacter(ch.id, txt);
      onPlayAudio({
        title: `${ch.canonical_name} · 自定义试音`,
        subtitle: txt.slice(0, 40),
        url: res.audio_url,
      });
    } catch (e: unknown) {
      alert((e as Error).message);
    } finally {
      setAuditioningId(null);
    }
  };

  const handleUpdateField = async (charId: string, patch: Partial<Character>) => {
    try {
      await api.updateCharacter(charId, patch);
      await onRefreshAll();
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  const handleMergeSelected = async () => {
    if (selectedIds.length < 2) return;
    const [targetId, ...sourceIds] = selectedIds;
    const target = characters.find((c) => c.id === targetId);
    if (!confirm(`确定将选中的 ${selectedIds.length} 个角色合并到「${target?.canonical_name}」吗？`)) return;
    try {
      await api.mergeCharacters(project.id, targetId, sourceIds);
      setSelectedIds([]);
      await onRefreshAll();
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  const handleAddCharacter = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    try {
      await api.createCharacter(project.id, {
        canonical_name: newName.trim(),
        gender: newGender,
        role_tier: 'supporting',
        voice_source: 'voice_design',
        voice_id: newGender === 'female' ? 'Kore' : 'Charon',
        voice_prompt:
          newGender === 'female'
            ? 'A clear, expressive Mandarin-speaking female character in her 20s.'
            : 'A clear, expressive Mandarin-speaking male character in his 20s.',
      });
      setNewName('');
      setShowAddModal(false);
      await onRefreshAll();
    } catch (err: unknown) {
      alert((err as Error).message);
    }
  };

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  return (
    <div className="space-y-6">
      {/* 顶部控制栏 */}
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
        <div>
          <h2 className="flex items-center gap-2 text-lg font-semibold text-stone-900">
            <Sparkles className="h-5 w-5 text-amber-600" />
            全书剧情浏览与角色选角工坊
          </h2>
          <p className="mt-0.5 text-xs text-stone-500">
            已分析章节：{analyzedCount} / {chapters.length} · 题材：{project.genre || '待识别'} ·
            已提取角色：{characters.length} 个
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-1.5 text-xs text-stone-600">
            <input
              type="checkbox"
              checked={forceAnalyze}
              onChange={(e) => setForceAnalyze(e.target.checked)}
              className="rounded border-stone-300 text-amber-600"
            />
            强制重跑已分析章节
          </label>
          <select
            value={analyzeLimit}
            onChange={(e) => setAnalyzeLimit(Number(e.target.value))}
            className="rounded-lg border border-stone-200 bg-white px-2.5 py-1.5 text-xs text-stone-700"
            title="选择 AI 浏览分析的章节范围"
          >
            <option value={0}>全书 ({chapters.length} 章)</option>
            {chapters.length > 3 && <option value={3}>前 3 章（快速试跑）</option>}
            {chapters.length > 10 && <option value={10}>前 10 章</option>}
            {chapters.length > 30 && <option value={30}>前 30 章</option>}
            <option value={-1}>自定义多选（已选 {customChapterIds.length} 章）</option>
          </select>
          <button
            onClick={handleAnalyze}
            className="inline-flex items-center gap-2 rounded-xl bg-stone-900 px-4 py-2 text-sm font-medium text-white hover:bg-stone-800"
          >
            <Sparkles className="h-4 w-4 text-amber-400" />
            1. AI 浏览剧情并提取演员表
          </button>
          {isNativeGemini && (
            <button
              onClick={handleDesignAll}
              disabled={characters.length === 0}
              className="inline-flex items-center gap-2 rounded-xl bg-amber-600 px-4 py-2 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-40"
            >
              <Wand2 className="h-4 w-4" />
              2. 一键批量捏定制音色
            </button>
          )}
          {characters.length > 0 && (
            <button
              onClick={onGoNextStep}
              className="rounded-xl border border-amber-600 px-4 py-2 text-sm font-medium text-amber-700 hover:bg-amber-50"
            >
              下一步：剧本导演 →
            </button>
          )}
        </div>
      </div>

      {/* 自定义多选章节面板 */}
      {analyzeLimit === -1 && (
        <div className="rounded-2xl border border-amber-200 bg-amber-50/40 p-4 shadow-xs">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-stone-800">
                勾选要让 AI 浏览分析的章节（已选 {customChapterIds.length} / {chapters.length}）
              </span>
              <button
                type="button"
                onClick={() => setCustomChapterIds(chapters.map((c) => c.id))}
                className="rounded border border-stone-300 bg-white px-2 py-0.5 text-stone-700 hover:bg-stone-100"
              >
                全选
              </button>
              <button
                type="button"
                onClick={() => setCustomChapterIds([])}
                className="rounded border border-stone-300 bg-white px-2 py-0.5 text-stone-700 hover:bg-stone-100"
              >
                清空
              </button>
              <button
                type="button"
                onClick={() =>
                  setCustomChapterIds(chapters.filter((c) => c.analysis_status !== 'done').map((c) => c.id))
                }
                className="rounded border border-stone-300 bg-white px-2 py-0.5 text-stone-700 hover:bg-stone-100"
              >
                仅选未分析
              </button>
            </div>
            <div className="flex items-center gap-1.5">
              <input
                type="text"
                value={rangeInput}
                onChange={(e) => setRangeInput(e.target.value)}
                placeholder="如 1-10"
                className="w-20 rounded border border-stone-300 bg-white px-2 py-0.5 text-xs"
              />
              <button
                type="button"
                onClick={applyChapterRange}
                className="rounded bg-stone-800 px-2.5 py-0.5 text-xs text-white hover:bg-stone-700"
              >
                按范围勾选
              </button>
            </div>
          </div>
          <div className="grid max-h-56 select-none grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2 md:grid-cols-3">
            {chapters.map((ch, idx) => {
              const checked = customChapterIds.includes(ch.id);
              return (
                <div
                  key={ch.id}
                  onClick={(e) => {
                    const { nextIds, nextAnchor } = computeNextSelection(
                      chapters,
                      customChapterIds,
                      idx,
                      lastAnchorIdx,
                      e
                    );
                    setCustomChapterIds(nextIds);
                    setLastAnchorIdx(nextAnchor);
                  }}
                  title="点击勾选；支持 Shift 连续多选 / Ctrl 多选"
                  className={`flex cursor-pointer items-center justify-between gap-2 rounded-lg border px-2.5 py-1.5 text-xs ${
                    checked ? 'border-amber-500 bg-white text-stone-900' : 'border-stone-200 bg-white/60 text-stone-600'
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={checked}
                      readOnly
                      className="rounded border-stone-300 text-amber-600"
                    />
                    <span className="truncate">
                      {ch.chapter_index}. {ch.title}
                    </span>
                  </span>
                  {ch.analysis_status === 'done' && (
                    <span className="shrink-0 text-[10px] text-emerald-600">已分析</span>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* 章节剧情梗概折叠面板 */}
      <div className="rounded-2xl border border-stone-200 bg-white shadow-xs">
        <button
          onClick={() => setShowSynopses(!showSynopses)}
          className="flex w-full items-center justify-between px-5 py-3.5 text-left text-sm font-semibold text-stone-800 hover:bg-stone-50"
        >
          <span>全书章节剧情梗概与情绪脉络（{analyzedCount}/{chapters.length}）</span>
          {showSynopses ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </button>
        {showSynopses && (
          <div className="max-h-72 divide-y divide-stone-100 overflow-y-auto border-t border-stone-200 px-5 py-2">
            {chapters.map((ch) => (
              <div key={ch.id} className="py-2.5 text-xs">
                <div className="flex items-center gap-2">
                  <span className="font-semibold text-stone-900">{ch.title}</span>
                  {ch.scene_mood && (
                    <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] text-amber-700">
                      {ch.scene_mood}
                    </span>
                  )}
                </div>
                <p className="mt-1 leading-relaxed text-stone-600">
                  {ch.synopsis || '尚未分析，请先点击「AI 浏览剧情并提取演员表」'}
                </p>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 演员表操作条 */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Users className="h-4 w-4 text-stone-600" />
          <span className="text-sm font-semibold text-stone-800">演员表与音色分配</span>
          {selectedIds.length >= 2 && (
            <button
              onClick={handleMergeSelected}
              className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1 text-xs font-medium text-white hover:bg-indigo-700"
            >
              <GitMerge className="h-3.5 w-3.5" />
              合并选中的 {selectedIds.length} 个重复角色
            </button>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {characters.length > 0 && (
            <button
              onClick={async () => {
                setAutoAssigning(true);
                try {
                  const res = await api.autoAssignVoices(project.id);
                  await onRefreshAll();
                  alert(`已为 ${res.updated} 个角色智能分配最贴合的音色！`);
                } catch (e: unknown) {
                  alert((e as Error).message);
                } finally {
                  setAutoAssigning(false);
                }
              }}
              disabled={autoAssigning}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-800 hover:bg-amber-100 disabled:opacity-50"
            >
              {autoAssigning ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wand2 className="h-3.5 w-3.5" />}
              AI 智能分配音色
            </button>
          )}
          <button
            onClick={() => setShowAddModal(true)}
            className="inline-flex items-center gap-1 rounded-lg border border-stone-300 bg-white px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50"
          >
            <Plus className="h-3.5 w-3.5" />
            手动添加角色
          </button>
        </div>
      </div>

      {/* 演员卡片列表 */}
      {characters.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-stone-300 bg-white py-14 text-center text-sm text-stone-400">
          暂无角色档案，请点击上方「AI 浏览剧情并提取演员表」
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {characters.map((ch) => {
            const tier = TIER_META[ch.role_tier] || TIER_META.supporting;
            const isDesigned = ch.voice_id.startsWith('voice_');
            const isSelected = selectedIds.includes(ch.id);

            return (
              <div
                key={ch.id}
                className={`flex flex-col justify-between rounded-2xl border bg-white p-5 shadow-xs transition ${
                  isSelected ? 'border-indigo-500 ring-2 ring-indigo-100' : 'border-stone-200'
                }`}
              >
                <div className="space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex items-center gap-2.5">
                      <input
                        type="checkbox"
                        checked={isSelected}
                        onChange={() => toggleSelect(ch.id)}
                        title="勾选用于合并重复角色"
                        className="rounded border-stone-300 text-indigo-600"
                      />
                      <div>
                        <div className="flex items-center gap-2">
                          <span className="text-base font-bold text-stone-900">{ch.canonical_name}</span>
                          <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${tier.cls}`}>
                            {tier.label}
                          </span>
                          <span className="text-xs text-stone-400">
                            {ch.gender === 'male' ? '男' : ch.gender === 'female' ? '女' : '中性'}
                          </span>
                        </div>
                        {ch.aliases.length > 0 && (
                          <div className="mt-0.5 text-xs text-stone-500">别名：{ch.aliases.join('、')}</div>
                        )}
                      </div>
                    </div>
                    <button
                      onClick={async () => {
                        if (confirm(`删除角色「${ch.canonical_name}」？`)) {
                          await api.deleteCharacter(ch.id);
                          await onRefreshAll();
                        }
                      }}
                      className="rounded p-1 text-stone-300 hover:bg-rose-50 hover:text-rose-600"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>

                  {(ch.personality || ch.vocal_clues) && (
                    <div className="rounded-lg bg-stone-50 px-3 py-2 text-xs text-stone-600">
                      {ch.personality && <span>性格：{ch.personality}</span>}
                      {ch.vocal_clues && <span className="ml-2 text-amber-700">声线线索：{ch.vocal_clues}</span>}
                      {ch.role_tier === 'narrator' && (
                        <div className="mt-1 text-[11px] text-amber-700">
                          长篇旁白建议点击下方「AI 捏定制音色」生成专属平稳说书人声线，跨句听感最连贯。
                        </div>
                      )}
                    </div>
                  )}

                  <div>
                    <label className="mb-1 block text-xs font-medium text-stone-600">中文音色定位</label>
                    <input
                      type="text"
                      defaultValue={ch.voice_description_zh}
                      onBlur={(e) => {
                        if (e.target.value !== ch.voice_description_zh) {
                          handleUpdateField(ch.id, { voice_description_zh: e.target.value });
                        }
                      }}
                      className="w-full rounded-lg border border-stone-200 px-2.5 py-1.5 text-xs focus:border-amber-500 focus:outline-none"
                    />
                  </div>

                  <div>
                    <label className="mb-1 flex items-center justify-between text-xs font-medium text-stone-600">
                      <span>Voice Design 音色描述提示词</span>
                      <span className="font-mono text-[11px] text-stone-400">
                        {isDesigned ? `定制ID: ${ch.voice_id.slice(0, 14)}...` : `兜底预置: ${ch.voice_id}`}
                      </span>
                    </label>
                    <textarea
                      rows={2}
                      defaultValue={ch.voice_prompt}
                      onBlur={(e) => {
                        if (e.target.value !== ch.voice_prompt) {
                          handleUpdateField(ch.id, { voice_prompt: e.target.value });
                        }
                      }}
                      className="w-full rounded-lg border border-stone-200 px-2.5 py-1.5 text-xs leading-relaxed focus:border-amber-500 focus:outline-none"
                    />
                  </div>

                  <div className="grid grid-cols-2 gap-2 text-xs">
                    <select
                      value={ch.gender}
                      onChange={(e) =>
                        handleUpdateField(ch.id, { gender: e.target.value as Character['gender'] })
                      }
                      className="rounded-lg border border-stone-200 px-2 py-1.5"
                    >
                      <option value="male">男声 (male)</option>
                      <option value="female">女声 (female)</option>
                      <option value="neutral">中性 (neutral)</option>
                    </select>
                    <select
                      value={
                        [
                          ...customVoicePool,
                          ...drama3Voices.map((v) => v.id),
                        ...indexttsVoices.map((v) => v.id),
                          ...prebuiltVoices.map((v) => v.id),
                          ...openaiVoices.map((v) => v.id),
                        ].includes(ch.voice_id)
                          ? ch.voice_id
                          : ''
                      }
                      onChange={(e) => {
                        if (e.target.value) {
                          handleUpdateField(ch.id, {
                            voice_source: 'prebuilt',
                            voice_id: e.target.value,
                          });
                        }
                      }}
                      className="rounded-lg border border-stone-200 px-2 py-1.5"
                    >
                      <option value="">
                        {isDesigned
                          ? '当前使用 Voice Design 定制音色'
                          : isOpenAITTS
                          ? `选择音色（当前: ${ch.voice_id || '未指定'}）`
                          : '切换预置音色...'}
                      </option>
                      {ttsProvider === 'drama3' && (drama3Voices.length > 0 || customVoicePool.length > 0) && (
                        <optgroup label="Drama 3 音色库">
                          {drama3Voices.map((dv) => (
                            <option key={`d3-${dv.id}`} value={dv.id}>
                              {dv.name}
                            </option>
                          ))}
                          {customVoicePool
                            .filter((cv) => !drama3Voices.some((dv) => dv.id === cv))
                            .map((cv) => (
                              <option key={`d3c-${cv}`} value={cv}>
                                {cv}
                              </option>
                            ))}
                        </optgroup>
                      )}
                      {ttsProvider === 'openai_compatible' && (indexttsVoices.length > 0 || customVoicePool.length > 0) && (
                        <optgroup label="IndexTTS 本地标注音色库">
                          {indexttsVoices.map((iv) => (
                            <option key={`it-${iv.id}`} value={iv.id}>
                              {iv.name}
                            </option>
                          ))}
                          {customVoicePool
                            .filter((cv) => !indexttsVoices.some((iv) => iv.id === cv))
                            .filter((cv) => indexttsVoices.length === 0 || !/^[0-9a-f]{8}-/i.test(cv))
                            .map((cv) => (
                              <option key={`custom-${cv}`} value={cv}>
                                {cv}
                              </option>
                            ))}
                        </optgroup>
                      )}
                      {(ttsProvider === 'gemini_native' || ttsProvider === 'gemini_relay' || !ttsProvider) && (
                        <optgroup label="Gemini 预置音色">
                          {prebuiltVoices.map((pv) => (
                            <option key={pv.id} value={pv.id}>
                              {pv.name} ({pv.gender === 'male' ? '男' : '女'}·{pv.style})
                            </option>
                          ))}
                        </optgroup>
                      )}
                      {openaiVoices.length > 0 && (
                        <optgroup label="OpenAI 标准音色">
                          {openaiVoices.map((ov) => (
                            <option key={ov.id} value={ov.id}>
                              {ov.name} ({ov.style})
                            </option>
                          ))}
                        </optgroup>
                      )}
                    </select>
                  </div>

                  {isOpenAITTS && (
                    <div>
                      <label className="mb-1 block text-[11px] font-medium text-stone-500">
                        OpenAI 兼容音色 ID（可直接手动输入中转站支持的任意音色名）
                      </label>
                      <input
                        type="text"
                        defaultValue={ch.voice_id}
                        onBlur={(e) => {
                          const val = e.target.value.trim();
                          if (val && val !== ch.voice_id) {
                            handleUpdateField(ch.id, { voice_source: 'prebuilt', voice_id: val });
                          }
                        }}
                        placeholder="如：Charon / alloy / 自定义音色ID"
                        className="w-full rounded-lg border border-stone-200 px-2.5 py-1 font-mono text-xs focus:border-amber-500 focus:outline-none"
                      />
                    </div>
                  )}
                </div>

                {/* 底部操作与试听 */}
                <div className="mt-4 space-y-2 border-t border-stone-100 pt-3">
                  {isNativeGemini && (
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => handleDesignOne(ch)}
                        disabled={designingId === ch.id}
                        className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-700 disabled:opacity-50"
                      >
                        {designingId === ch.id ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <Wand2 className="h-3.5 w-3.5" />
                        )}
                        {isDesigned ? '重新捏音色' : 'AI 捏定制音色'}
                      </button>
                      {ch.sample_audio_path && (
                        <button
                          onClick={() =>
                            onPlayAudio({
                              title: `${ch.canonical_name} · 原生音色样本`,
                              url: `/api/audio/sample/${ch.id}?kind=sample&t=${Date.now()}`,
                            })
                          }
                          className="inline-flex items-center gap-1 rounded-lg border border-stone-300 px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50"
                        >
                          <Play className="h-3.5 w-3.5 text-amber-600" />
                          样本
                        </button>
                      )}
                    </div>
                  )}
                  <div className="flex items-center gap-1.5">
                    <input
                      type="text"
                      value={auditionTexts[ch.id] ?? ''}
                      onChange={(e) =>
                        setAuditionTexts((prev) => ({ ...prev, [ch.id]: e.target.value }))
                      }
                      placeholder="直接点试音播参考原声（无本地原声时用此台词合成）"
                      className="flex-1 rounded-lg border border-stone-200 px-2.5 py-1 text-xs focus:border-amber-500 focus:outline-none"
                    />
                    <button
                      onClick={() => handleAudition(ch)}
                      disabled={auditioningId === ch.id}
                      className="inline-flex items-center gap-1 rounded-lg bg-stone-800 px-2.5 py-1 text-xs text-white hover:bg-stone-700 disabled:opacity-50"
                    >
                      {auditioningId === ch.id ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Play className="h-3 w-3" />
                      )}
                      试音
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* 手动添加角色弹窗 */}
      {showAddModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/50 p-4">
          <form onSubmit={handleAddCharacter} className="w-full max-w-sm space-y-4 rounded-2xl bg-white p-6 shadow-xl">
            <h3 className="text-base font-semibold text-stone-900">添加新角色</h3>
            <input
              type="text"
              required
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              placeholder="角色标准名（如：韩立）"
              className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
            />
            <select
              value={newGender}
              onChange={(e) => setNewGender(e.target.value as 'male' | 'female' | 'neutral')}
              className="w-full rounded-lg border border-stone-300 px-3 py-2 text-sm"
            >
              <option value="male">男声</option>
              <option value="female">女声</option>
              <option value="neutral">中性</option>
            </select>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowAddModal(false)}
                className="rounded-lg px-4 py-2 text-sm text-stone-600 hover:bg-stone-100"
              >
                取消
              </button>
              <button type="submit" className="rounded-lg bg-amber-600 px-4 py-2 text-sm font-medium text-white">
                确认添加
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};
