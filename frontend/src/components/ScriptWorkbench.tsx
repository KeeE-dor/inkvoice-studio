import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Clapperboard,
  Loader2,
  Merge,
  Mic,
  Play,
  Plus,
  Scissors,
  Trash2,
} from 'lucide-react';
import { api } from '../api';
import type { Chapter, Character, JobStatus, PlayTrack, Project, ScriptLine } from '../types';
import { computeNextSelection } from '../utils/selection';

interface Props {
  project: Project;
  chapters: Chapter[];
  characters: Character[];
  onRefreshAll: () => Promise<void>;
  onTrackJob: (job: JobStatus, onDone?: () => void) => void;
  onPlayAudio: (track: PlayTrack) => void;
  onPlayPlaylist: (tracks: PlayTrack[]) => void;
  onGoNextStep: () => void;
}

const STYLE_PRESETS = [
  { label: '中性（留空防漂移）', value: '' },
  { label: '压低耳语 (whispering urgently)', value: 'whispering urgently' },
  { label: '冷漠嘲讽 (cold and sarcastic)', value: 'cold and sarcastic, slow pace' },
  { label: '愤怒喝斥 (angry and intense)', value: 'angry and intense' },
  { label: '温柔怀念 (warm and nostalgic)', value: 'warm and nostalgic' },
  { label: '忍泪哽咽 (trembling, holding back tears)', value: 'trembling, holding back tears' },
  { label: '急促紧张 (out of breath, urgent)', value: 'out of breath, urgent' },
  { label: '欢快兴奋 (cheerful and excited)', value: 'cheerful and excited' },
];

const QUICK_TAGS = ['<short pause>', '<long pause>', '<sigh>', '<chuckle>', '<laugh>', '<gasp>', '<breath>', '<whispers>', '<sob>'];

const SPEAKER_COLORS = [
  'bg-stone-100 text-stone-800 border-stone-300',
  'bg-amber-50 text-amber-900 border-amber-300',
  'bg-sky-50 text-sky-900 border-sky-300',
  'bg-emerald-50 text-emerald-900 border-emerald-300',
  'bg-violet-50 text-violet-900 border-violet-300',
  'bg-rose-50 text-rose-900 border-rose-300',
];

export const ScriptWorkbench: React.FC<Props> = ({
  project,
  chapters,
  characters,
  onRefreshAll,
  onTrackJob,
  onPlayAudio,
  onPlayPlaylist,
  onGoNextStep,
}) => {
  const [selectedChapterId, setSelectedChapterId] = useState<string>(chapters[0]?.id || '');
  const [lines, setLines] = useState<ScriptLine[]>([]);
  const [loadingLines, setLoadingLines] = useState(false);
  const [enableReview, setEnableReview] = useState(true);
  const [forceDirect, setForceDirect] = useState(false);
  const [onlyWarnings, setOnlyWarnings] = useState(false);
  const [synthingLineId, setSynthingLineId] = useState<string | null>(null);
  const [checkedChapterIds, setCheckedChapterIds] = useState<string[]>([]);
  const [lastAnchorIdx, setLastAnchorIdx] = useState<number | null>(null);
  const [rangeInput, setRangeInput] = useState('1-3');
  const [selectedLineIds, setSelectedLineIds] = useState<string[]>([]);
  const [lineAnchorIdx, setLineAnchorIdx] = useState<number | null>(null);
  const [batchDeleting, setBatchDeleting] = useState(false);

  useEffect(() => {
    if (chapters.length === 0) {
      if (selectedChapterId) setSelectedChapterId('');
      setLines([]);
      return;
    }
    if (!chapters.some((c) => c.id === selectedChapterId)) {
      setSelectedChapterId(chapters[0].id);
    }
  }, [chapters, selectedChapterId]);

  useEffect(() => {
    setSelectedLineIds([]);
    setLineAnchorIdx(null);
  }, [selectedChapterId]);

  const loadLines = async (chapId: string) => {
    if (!chapId) return;
    setLoadingLines(true);
    try {
      const res = await api.listLines(chapId);
      setLines(res.lines);
    } catch {
      setLines([]);
    } finally {
      setLoadingLines(false);
    }
  };

  useEffect(() => {
    if (selectedChapterId) {
      loadLines(selectedChapterId);
    }
  }, [selectedChapterId]);

  const activeChapter = chapters.find((c) => c.id === selectedChapterId);

  // 当后台任务分段入库新台词或更新合成状态时，静默刷新当前章节台词列表
  useEffect(() => {
    if (!selectedChapterId || !activeChapter) return;
    let cancelled = false;
    api
      .listLines(selectedChapterId)
      .then((res) => {
        if (!cancelled) setLines(res.lines);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [
    selectedChapterId,
    activeChapter?.line_count,
    activeChapter?.done_line_count,
    activeChapter?.script_status,
  ]);

  const speakerColorMap = useMemo(() => {
    const map: Record<string, string> = { 旁白: SPEAKER_COLORS[0] };
    characters.forEach((c, i) => {
      if (c.canonical_name !== '旁白') {
        map[c.canonical_name] = SPEAKER_COLORS[(i % (SPEAKER_COLORS.length - 1)) + 1];
      }
    });
    return map;
  }, [characters]);

  const handleDirectChapter = async (allOrChecked: boolean) => {
    try {
      const targetIds = allOrChecked
        ? checkedChapterIds.length > 0
          ? checkedChapterIds
          : undefined
        : selectedChapterId
        ? [selectedChapterId]
        : undefined;
      const res = await api.startDirect(project.id, {
        chapter_ids: targetIds,
        force: allOrChecked ? forceDirect : true,
        enable_review: enableReview,
      });
      onTrackJob(res.job, async () => {
        await onRefreshAll();
        if (selectedChapterId) await loadLines(selectedChapterId);
      });
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  const applyChapterRange = () => {
    const m = rangeInput.trim().match(/^(\d+)\s*[-~到至]\s*(\d+)$/);
    if (!m) {
      alert('请输入类似 1-3 的章节序号范围');
      return;
    }
    const start = Number(m[1]);
    const end = Number(m[2]);
    const ids = chapters
      .filter((c) => c.chapter_index >= Math.min(start, end) && c.chapter_index <= Math.max(start, end))
      .map((c) => c.id);
    setCheckedChapterIds((prev) => Array.from(new Set([...prev, ...ids])));
  };

  const handleUpdateLine = async (lineId: string, patch: Partial<ScriptLine>) => {
    try {
      const res = await api.updateLine(lineId, patch);
      setLines((prev) => prev.map((l) => (l.id === lineId ? res.line : l)));
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  const handleSynthOne = async (lineId: string) => {
    setSynthingLineId(lineId);
    try {
      const res = await api.synthLine(lineId);
      setLines((prev) => prev.map((l) => (l.id === lineId ? res.line : l)));
      onPlayAudio({
        title: `${res.line.speaker_name}`,
        subtitle: res.line.source_text.slice(0, 40),
        url: `/api/audio/line/${lineId}?t=${Date.now()}`,
      });
      await onRefreshAll();
    } catch (e: unknown) {
      alert((e as Error).message);
    } finally {
      setSynthingLineId(null);
    }
  };

  const handlePlayChapter = () => {
    const ready = lines.filter((l) => l.synth_status === 'done' && l.audio_path);
    if (ready.length === 0) {
      alert('本章还没有已合成的台词音频');
      return;
    }
    const seenPaths = new Set<string>();
    const tracks: PlayTrack[] = [];
    for (const l of ready) {
      if (seenPaths.has(l.audio_path)) continue;
      seenPaths.add(l.audio_path);
      tracks.push({
        title: `${l.speaker_name} · #${l.line_index + 1}`,
        subtitle: l.source_text.slice(0, 50),
        url: `/api/audio/line/${l.id}`,
      });
    }
    onPlayPlaylist(tracks);
  };

  const visibleLines = onlyWarnings ? lines.filter((l) => l.qc_warning || l.synth_status !== 'done') : lines;

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* 左侧章节树 */}
      <div className="rounded-2xl border border-stone-200 bg-white p-4 shadow-xs lg:col-span-3">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-stone-800">章节目录（{chapters.length}）</h3>
          {checkedChapterIds.length > 0 && (
            <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium text-amber-800">
              已勾选 {checkedChapterIds.length} 章
            </span>
          )}
        </div>
        <div className="mb-2.5 space-y-1.5 rounded-xl bg-stone-50 p-2 text-[11px]">
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              onClick={() => setCheckedChapterIds(chapters.map((c) => c.id))}
              className="rounded border border-stone-200 bg-white px-2 py-0.5 text-stone-600 hover:bg-stone-100"
            >
              全选
            </button>
            <button
              type="button"
              onClick={() => setCheckedChapterIds([])}
              className="rounded border border-stone-200 bg-white px-2 py-0.5 text-stone-600 hover:bg-stone-100"
            >
              清空
            </button>
            <button
              type="button"
              onClick={() =>
                setCheckedChapterIds(chapters.filter((c) => c.analysis_status === 'done').map((c) => c.id))
              }
              className="rounded border border-stone-200 bg-white px-2 py-0.5 text-emerald-700 hover:bg-emerald-50"
            >
              已分析
            </button>
            <button
              type="button"
              onClick={() =>
                setCheckedChapterIds(
                  chapters.filter((c) => c.script_status !== 'done' || c.line_count === 0).map((c) => c.id)
                )
              }
              className="rounded border border-stone-200 bg-white px-2 py-0.5 text-stone-600 hover:bg-stone-100"
            >
              未编排
            </button>
          </div>
          <div className="flex items-center gap-1">
            <input
              type="text"
              value={rangeInput}
              onChange={(e) => setRangeInput(e.target.value)}
              placeholder="1-3"
              className="w-16 rounded border border-stone-200 bg-white px-1.5 py-0.5 text-[11px]"
            />
            <button
              type="button"
              onClick={applyChapterRange}
              className="rounded bg-stone-800 px-2 py-0.5 text-[11px] text-white hover:bg-stone-700"
            >
              范围勾选
            </button>
          </div>
        </div>
        <div className="max-h-[65vh] select-none space-y-1.5 overflow-y-auto pr-1">
          {chapters.map((ch, idx) => {
            const active = ch.id === selectedChapterId;
            const checked = checkedChapterIds.includes(ch.id);
            const handleSelect = (e: React.MouseEvent, forceToggle: boolean) => {
              if (e.shiftKey || e.ctrlKey || e.metaKey || forceToggle) {
                const { nextIds, nextAnchor } = computeNextSelection(
                  chapters,
                  checkedChapterIds,
                  idx,
                  lastAnchorIdx,
                  e
                );
                setCheckedChapterIds(nextIds);
                setLastAnchorIdx(nextAnchor);
              } else {
                setSelectedChapterId(ch.id);
                setLastAnchorIdx(idx);
              }
            };
            return (
              <div
                key={ch.id}
                onClick={(e) => handleSelect(e, false)}
                title="点击查看剧本；Ctrl+点击多选，Shift+点击连续多选"
                className={`flex cursor-pointer items-start gap-2 rounded-xl border p-2.5 text-left transition ${
                  active
                    ? 'border-amber-500 bg-amber-50/80'
                    : checked
                    ? 'border-amber-300 bg-amber-50/30'
                    : 'border-stone-100 hover:border-stone-300 hover:bg-stone-50'
                }`}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  readOnly
                  onClick={(e) => {
                    e.stopPropagation();
                    handleSelect(e, true);
                  }}
                  className="mt-0.5 rounded border-stone-300 text-amber-600"
                  title="勾选（支持 Shift 连续多选 / Ctrl 多选）"
                />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-xs font-semibold text-stone-900">
                    {ch.chapter_index}. {ch.title}
                  </div>
                  <div className="mt-1 flex items-center justify-between text-[11px] text-stone-500">
                    <span className="flex items-center gap-1.5">
                      {ch.analysis_status === 'done' ? (
                        <span className="rounded bg-emerald-50 px-1.5 py-0.2 text-[10px] font-medium text-emerald-700">
                          已分析
                        </span>
                      ) : (
                        <span className="rounded bg-stone-100 px-1.5 py-0.2 text-[10px] text-stone-400">
                          未分析
                        </span>
                      )}
                      <span>{ch.script_status === 'done' && ch.line_count > 0 ? `${ch.line_count} 句` : '未编排'}</span>
                    </span>
                    <span className="flex items-center gap-1">
                      {ch.warning_count > 0 && (
                        <span className="text-amber-600">⚠ {ch.warning_count}</span>
                      )}
                      {ch.done_line_count > 0 && (
                        <span className="text-emerald-600">
                          {ch.done_line_count}/{ch.line_count}
                        </span>
                      )}
                    </span>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* 右侧导演编排区 */}
      <div className="space-y-4 lg:col-span-9">
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-stone-200 bg-white p-4 shadow-xs">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold text-stone-900">
              <Clapperboard className="h-4 w-4 text-amber-600" />
              {activeChapter ? activeChapter.title : '剧本导演工作台'}
            </h2>
            <p className="mt-0.5 text-xs text-stone-500">
              大模型已结合剧情拆分对白并填入读法 (`style`) 与行内表演标签，可逐句微调并立即试听重录
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <label className="flex items-center gap-1 text-xs text-stone-600">
              <input
                type="checkbox"
                checked={enableReview}
                onChange={(e) => setEnableReview(e.target.checked)}
                className="rounded border-stone-300 text-amber-600"
              />
              二轮审校
            </label>
            <label className="flex items-center gap-1 text-xs text-stone-600">
              <input
                type="checkbox"
                checked={forceDirect}
                onChange={(e) => setForceDirect(e.target.checked)}
                className="rounded border-stone-300 text-amber-600"
              />
              重排已有章节
            </label>
            <button
              onClick={() => handleDirectChapter(false)}
              disabled={!selectedChapterId}
              className="rounded-lg bg-stone-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-stone-800 disabled:opacity-40"
            >
              AI 编排本章
            </button>
            <button
              onClick={() => handleDirectChapter(true)}
              className="rounded-lg bg-amber-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-amber-700"
            >
              {checkedChapterIds.length > 0 ? `AI 编排已选 (${checkedChapterIds.length} 章)` : '批量编排全书'}
            </button>
            <button
              onClick={async () => {
                if (!selectedChapterId) return;
                try {
                  const res = await api.mergeConsecutive(selectedChapterId);
                  setLines(res.lines);
                  await onRefreshAll();
                  alert(`已合并同角色连续台词：${res.before} 句 → ${res.after} 句`);
                } catch (e: unknown) {
                  alert((e as Error).message);
                }
              }}
              disabled={!selectedChapterId || lines.length < 2}
              className="rounded-lg border border-stone-300 px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50 disabled:opacity-40"
              title="将连续同一说话人的相邻句子合并（≤400字），大幅减少 TTS 请求数"
            >
              合并同角色连句
            </button>
            <button
              onClick={handlePlayChapter}
              className="inline-flex items-center gap-1 rounded-lg border border-stone-300 px-3 py-1.5 text-xs font-medium text-stone-700 hover:bg-stone-50"
            >
              <Play className="h-3.5 w-3.5 text-amber-600" />
              连播本章
            </button>
            <button
              onClick={onGoNextStep}
              className="rounded-lg border border-amber-600 px-3 py-1.5 text-xs font-medium text-amber-700 hover:bg-amber-50"
            >
              下一步：合成与导出 →
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-stone-500">
          <div className="flex flex-wrap items-center gap-2">
            <span>当前显示 {visibleLines.length} / {lines.length} 句台词</span>
            {visibleLines.length > 0 && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedLineIds(visibleLines.map((l) => l.id));
                    setLineAnchorIdx(0);
                  }}
                  className="rounded border border-stone-200 bg-white px-2 py-0.5 text-[11px] text-stone-700 hover:bg-stone-100"
                >
                  全选当前
                </button>
                {selectedLineIds.length > 0 && (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedLineIds([]);
                        setLineAnchorIdx(null);
                      }}
                      className="rounded border border-stone-200 bg-white px-2 py-0.5 text-[11px] text-stone-700 hover:bg-stone-100"
                    >
                      清空选择
                    </button>
                    <button
                      type="button"
                      disabled={batchDeleting}
                      onClick={async () => {
                        if (!confirm(`确定要批量删除已选中的 ${selectedLineIds.length} 句台词吗？`)) return;
                        setBatchDeleting(true);
                        try {
                          await api.batchDeleteLines(selectedLineIds);
                          const delSet = new Set(selectedLineIds);
                          setLines((prev) => prev.filter((item) => !delSet.has(item.id)));
                          setSelectedLineIds([]);
                          setLineAnchorIdx(null);
                          await onRefreshAll();
                        } catch (e: unknown) {
                          alert((e as Error).message);
                        } finally {
                          setBatchDeleting(false);
                        }
                      }}
                      className="inline-flex items-center gap-1 rounded bg-rose-600 px-2.5 py-0.5 text-[11px] font-medium text-white hover:bg-rose-700 disabled:opacity-50"
                    >
                      <Trash2 className="h-3 w-3" />
                      批量删除已选 ({selectedLineIds.length} 句)
                    </button>
                  </>
                )}
              </>
            )}
          </div>
          <label className="flex items-center gap-1.5">
            <input
              type="checkbox"
              checked={onlyWarnings}
              onChange={(e) => setOnlyWarnings(e.target.checked)}
              className="rounded border-stone-300 text-amber-600"
            />
            只看未合成 / 有告警句
          </label>
        </div>

        {loadingLines ? (
          <div className="flex items-center justify-center rounded-2xl border border-stone-200 bg-white py-16 text-sm text-stone-400">
            <Loader2 className="mr-2 h-5 w-5 animate-spin" /> 加载剧本中...
          </div>
        ) : visibleLines.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-stone-300 bg-white py-16 text-center text-sm text-stone-400">
            本章尚未编排剧本，请点击上方「AI 编排本章」或「批量编排全书」
          </div>
        ) : (
          <div className="space-y-3">
            {visibleLines.map((ln, idx) => {
              const badgeCls = speakerColorMap[ln.speaker_name] || SPEAKER_COLORS[1];
              return (
                <div
                  key={ln.id}
                  className={`rounded-2xl border bg-white p-4 shadow-xs transition ${
                    ln.qc_warning ? 'border-amber-400 bg-amber-50/20' : 'border-stone-200'
                  }`}
                >
                  <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="checkbox"
                        checked={selectedLineIds.includes(ln.id)}
                        onClick={(e) => {
                          e.stopPropagation();
                          const { nextIds, nextAnchor } = computeNextSelection(
                            visibleLines,
                            selectedLineIds,
                            idx,
                            lineAnchorIdx,
                            { shiftKey: e.shiftKey, ctrlKey: e.ctrlKey, metaKey: e.metaKey }
                          );
                          setSelectedLineIds(nextIds);
                          setLineAnchorIdx(nextAnchor);
                        }}
                        onChange={() => {}}
                        title="勾选（支持 Shift 连续多选 / Ctrl 多选）"
                        className="rounded border-stone-300 text-amber-600"
                      />
                      <span className="font-mono text-xs text-stone-400">#{ln.line_index + 1}</span>
                      <select
                        value={ln.character_id || ''}
                        onChange={(e) => {
                          const ch = characters.find((c) => c.id === e.target.value);
                          if (ch) {
                            handleUpdateLine(ln.id, {
                              character_id: ch.id,
                              speaker_name: ch.canonical_name,
                            });
                          }
                        }}
                        className={`rounded-lg border px-2.5 py-1 text-xs font-semibold ${badgeCls}`}
                      >
                        {!characters.some((c) => c.id === ln.character_id) && (
                          <option value="">{ln.speaker_name}</option>
                        )}
                        {characters.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.canonical_name}
                          </option>
                        ))}
                      </select>

                      <select
                        value={Number(ln.emotion_intensity ?? 0)}
                        onChange={(e) =>
                          handleUpdateLine(ln.id, { emotion_intensity: Number(e.target.value) })
                        }
                        title="本句情绪强度：自然（音色最稳）/ 适度（轻度有戏）/ 激烈（高潮爆发）"
                        className={`rounded-lg border px-2 py-1 text-xs font-medium ${
                          Number(ln.emotion_intensity ?? 0) >= 2
                            ? 'border-rose-300 bg-rose-50 text-rose-700'
                            : Number(ln.emotion_intensity ?? 0) === 1
                            ? 'border-amber-300 bg-amber-50 text-amber-800'
                            : 'border-stone-200 bg-stone-50 text-stone-600'
                        }`}
                      >
                        <option value={0}>自然</option>
                        <option value={1}>适度</option>
                        <option value={2}>激烈</option>
                      </select>

                      {ln.speaker_name !== '旁白' && (
                        <button
                          type="button"
                          onClick={() => handleUpdateLine(ln.id, { is_thought: !Boolean(ln.is_thought) })}
                          title="标记为角色心理活动/内心独白（试听与导出自动叠加轻度内心混响，无需重录）"
                          className={`rounded-lg border px-2 py-1 text-xs font-medium transition ${
                            Boolean(ln.is_thought)
                              ? 'border-indigo-400 bg-indigo-50 text-indigo-700'
                              : 'border-stone-200 bg-white text-stone-500 hover:border-indigo-300 hover:text-indigo-600'
                          }`}
                        >
                          💭 心理
                        </button>
                      )}

                      <input
                        type="text"
                        defaultValue={ln.emotion_zh}
                        placeholder="中文情绪"
                        onBlur={(e) => {
                          if (e.target.value !== ln.emotion_zh) {
                            handleUpdateLine(ln.id, { emotion_zh: e.target.value });
                          }
                        }}
                        className="w-28 rounded-lg border border-stone-200 px-2 py-1 text-xs text-stone-700"
                      />

                      <input
                        type="text"
                        defaultValue={ln.style}
                        placeholder="英文读法 style（留空=自然）"
                        onBlur={(e) => {
                          if (e.target.value !== ln.style) {
                            handleUpdateLine(ln.id, { style: e.target.value });
                          }
                        }}
                        className="w-48 rounded-lg border border-stone-200 px-2 py-1 text-xs font-mono text-stone-700"
                      />

                      <select
                        value=""
                        onChange={(e) => {
                          if (e.target.value !== '__none__') {
                            handleUpdateLine(ln.id, { style: e.target.value });
                          }
                        }}
                        className="rounded-lg border border-stone-200 bg-stone-50 px-2 py-1 text-[11px] text-stone-600"
                      >
                        <option value="__none__">快速读法...</option>
                        {STYLE_PRESETS.map((p) => (
                          <option key={p.label} value={p.value}>
                            {p.label}
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="flex items-center gap-1.5 text-xs">
                      <span className="text-stone-400">停顿</span>
                      <input
                        type="number"
                        step={50}
                        min={80}
                        max={2000}
                        defaultValue={ln.pause_after_ms}
                        onBlur={(e) => {
                          const v = Number(e.target.value);
                          if (v && v !== ln.pause_after_ms) {
                            handleUpdateLine(ln.id, { pause_after_ms: v });
                          }
                        }}
                        className="w-16 rounded-md border border-stone-200 px-1.5 py-0.5 text-center text-xs"
                      />
                      <span className="text-stone-400">ms</span>
                    </div>
                  </div>

                  {/* 台词编辑框 */}
                  <textarea
                    rows={2}
                    defaultValue={ln.tts_text}
                    onBlur={(e) => {
                      if (e.target.value !== ln.tts_text) {
                        handleUpdateLine(ln.id, { tts_text: e.target.value });
                      }
                    }}
                    className="w-full rounded-xl border border-stone-200 bg-stone-50/50 px-3 py-2 text-sm leading-relaxed text-stone-900 focus:border-amber-500 focus:bg-white focus:outline-none"
                  />

                  <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                    {/* 快捷标签插入 */}
                    <div className="flex flex-wrap items-center gap-1">
                      {QUICK_TAGS.map((tag) => (
                        <button
                          key={tag}
                          onClick={() =>
                            handleUpdateLine(ln.id, { tts_text: `${tag} ${ln.tts_text}`.trim() })
                          }
                          className="rounded bg-stone-100 px-1.5 py-0.5 font-mono text-[10px] text-stone-600 hover:bg-amber-100 hover:text-amber-800"
                          title={`在句首插入 ${tag}`}
                        >
                          {tag}
                        </button>
                      ))}
                    </div>

                    {/* 行操作按钮 */}
                    <div className="flex items-center gap-1.5">
                      {ln.qc_warning && (
                        <span className="inline-flex items-center gap-1 rounded bg-amber-100 px-2 py-0.5 text-[11px] text-amber-800">
                          <AlertTriangle className="h-3 w-3" />
                          {ln.qc_warning}
                        </span>
                      )}
                      {ln.duration_ms > 0 && (
                        <span className="font-mono text-[11px] text-emerald-700">
                          {(ln.duration_ms / 1000).toFixed(1)}s
                        </span>
                      )}

                      <button
                        onClick={() => handleSynthOne(ln.id)}
                        disabled={synthingLineId === ln.id}
                        className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-amber-700 disabled:opacity-50"
                      >
                        {synthingLineId === ln.id ? (
                          <Loader2 className="h-3 w-3 animate-spin" />
                        ) : (
                          <Mic className="h-3 w-3" />
                        )}
                        {ln.synth_status === 'done' ? '重录' : '合成'}
                      </button>

                      {ln.synth_status === 'done' && ln.audio_path && (
                        <button
                          onClick={() =>
                            onPlayAudio({
                              title: `${ln.speaker_name} · #${ln.line_index + 1}`,
                              subtitle: ln.source_text.slice(0, 40),
                              url: `/api/audio/line/${ln.id}?t=${Date.now()}`,
                            })
                          }
                          className="rounded-lg border border-stone-200 p-1.5 text-stone-700 hover:bg-stone-100"
                          title="试听此句"
                        >
                          <Play className="h-3.5 w-3.5 text-amber-600" />
                        </button>
                      )}

                      <button
                        onClick={async () => {
                          const mid = Math.floor(ln.tts_text.length / 2);
                          if (mid > 0) {
                            await api.splitLine(ln.id, mid);
                            await loadLines(selectedChapterId);
                          }
                        }}
                        className="rounded-lg border border-stone-200 p-1.5 text-stone-500 hover:bg-stone-100"
                        title="对半拆分为两句"
                      >
                        <Scissors className="h-3.5 w-3.5" />
                      </button>

                      {idx < visibleLines.length - 1 && (
                        <button
                          onClick={async () => {
                            await api.mergeLines([ln.id, visibleLines[idx + 1].id]);
                            await loadLines(selectedChapterId);
                          }}
                          className="rounded-lg border border-stone-200 p-1.5 text-stone-500 hover:bg-stone-100"
                          title="与下一句合并"
                        >
                          <Merge className="h-3.5 w-3.5" />
                        </button>
                      )}

                      <button
                        onClick={async () => {
                          await api.createLine(selectedChapterId, {
                            after_line_id: ln.id,
                            speaker_name: '旁白',
                            character_id: characters.find((c) => c.role_tier === 'narrator')?.id || null,
                            source_text: '（补充台词）',
                            tts_text: '（补充台词）',
                          });
                          await loadLines(selectedChapterId);
                        }}
                        className="rounded-lg border border-stone-200 p-1.5 text-stone-500 hover:bg-stone-100"
                        title="在下方插入一行"
                      >
                        <Plus className="h-3.5 w-3.5" />
                      </button>

                      <button
                        onClick={async () => {
                          await api.deleteLine(ln.id);
                          await loadLines(selectedChapterId);
                        }}
                        className="rounded-lg border border-stone-200 p-1.5 text-stone-400 hover:bg-rose-50 hover:text-rose-600"
                        title="删除此句"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
