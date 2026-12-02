import React, { useEffect, useState } from 'react';
import { Download, FileAudio, FolderOpen, FolderPlus, Headphones, Layers, Play, Plus, RefreshCw, Trash2, X } from 'lucide-react';
import { api } from '../api';
import type { Chapter, ExportFile, JobStatus, Project } from '../types';
import { computeNextSelection } from '../utils/selection';

interface ExportBundleDraft {
  id: string;
  name: string;
  chapter_ids: string[];
}

interface Props {
  project: Project;
  chapters: Chapter[];
  onRefreshAll: () => Promise<void>;
  onTrackJob: (job: JobStatus, onDone?: () => void) => void;
}

export const SynthExport: React.FC<Props> = ({
  project,
  chapters,
  onRefreshAll,
  onTrackJob,
}) => {
  const [selectedChapterIds, setSelectedChapterIds] = useState<string[]>([]);
  const [onlyPending, setOnlyPending] = useState(true);
  const [formats, setFormats] = useState<('mp3' | 'm4b' | 'lrc' | 'srt')[]>(['mp3', 'm4b', 'lrc']);
  const [loudnorm, setLoudnorm] = useState(true);
  const [mp3Bitrate, setMp3Bitrate] = useState('192k');
  const [m4bBitrate, setM4bBitrate] = useState('128k');
  const [exportsList, setExportsList] = useState<ExportFile[]>([]);
  const [exportDir, setExportDir] = useState<string>('');
  const [exportMode, setExportMode] = useState<'default' | 'bundles'>('default');
  const [bundles, setBundles] = useState<ExportBundleDraft[]>([]);
  const [rangeInput, setRangeInput] = useState('1-5');
  const [lastAnchorIdx, setLastAnchorIdx] = useState<number | null>(null);

  const loadExports = async () => {
    try {
      const res = await api.listExports(project.id);
      setExportsList(res.files);
      setExportDir(res.export_dir || '');
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadExports();
  }, [project.id]);

  const totalLines = chapters.reduce((acc, c) => acc + c.line_count, 0);
  const doneLines = chapters.reduce((acc, c) => acc + c.done_line_count, 0);
  const warningLines = chapters.reduce((acc, c) => acc + c.warning_count, 0);

  const toggleFormat = (fmt: 'mp3' | 'm4b' | 'lrc' | 'srt') => {
    setFormats((prev) => (prev.includes(fmt) ? prev.filter((x) => x !== fmt) : [...prev, fmt]));
  };

  const toggleChapter = (id: string) => {
    setSelectedChapterIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const handleSynthesize = async () => {
    try {
      const res = await api.startSynthesize(project.id, {
        chapter_ids: selectedChapterIds.length > 0 ? selectedChapterIds : undefined,
        only_pending_or_warnings: onlyPending,
      });
      onTrackJob(res.job, onRefreshAll);
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  const handleClearAudio = async (chapterIds: string[], label: string) => {
    if (chapterIds.length === 0) return;
    if (!confirm(`确定要删除「${label}」的所有已合成语音文件吗？（剧本台词会保留，状态重置为待合成）`)) {
      return;
    }
    try {
      const res = await api.clearChapterAudio(project.id, chapterIds);
      await onRefreshAll();
      alert(`已清空 ${res.cleared} 句已合成语音`);
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  const handleExport = async () => {
    if (formats.length === 0) {
      alert('请至少选择一种导出格式');
      return;
    }

    const confirmTargetChapters = (targetChapters: Chapter[]): boolean => {
      const missingLines = targetChapters.reduce(
        (acc, c) => acc + Math.max(0, c.line_count - c.done_line_count),
        0
      );
      const unscriptedChapters = targetChapters.filter((c) => c.line_count === 0).length;
      const warnLines = targetChapters.reduce((acc, c) => acc + c.warning_count, 0);
      if (missingLines === 0 && unscriptedChapters === 0 && warnLines === 0) {
        return true;
      }
      const details: string[] = [];
      if (unscriptedChapters > 0) details.push(`${unscriptedChapters} 章尚未编排台词`);
      if (missingLines > 0) details.push(`${missingLines} 句尚未完成配音合成（导出时将跳过未合成句）`);
      if (warnLines > 0) details.push(`${warnLines} 句存在声学质检告警`);
      return window.confirm(`当前导出范围存在未完整音频：\n• ${details.join('\n• ')}\n\n是否仍要继续导出？`);
    };

    if (exportMode === 'bundles') {
      const validBundles = bundles
        .map((b) => ({ name: b.name.trim(), chapter_ids: b.chapter_ids }))
        .filter((b) => b.name && b.chapter_ids.length > 0);
      if (validBundles.length === 0) {
        alert('请至少创建一个包含章节的导出分组');
        return;
      }
      const bundleChapterIds = new Set(validBundles.flatMap((b) => b.chapter_ids));
      const targetChapters = chapters.filter((c) => bundleChapterIds.has(c.id));
      if (!confirmTargetChapters(targetChapters)) {
        return;
      }
      try {
        const res = await api.startExport(project.id, {
          formats,
          bundles: validBundles,
          loudnorm,
          mp3_bitrate: mp3Bitrate,
          m4b_bitrate: m4bBitrate,
        });
        onTrackJob(res.job, async () => {
          await loadExports();
        });
      } catch (e: unknown) {
        alert((e as Error).message);
      }
      return;
    }
    const targetChapters =
      selectedChapterIds.length > 0
        ? chapters.filter((c) => selectedChapterIds.includes(c.id))
        : chapters;
    if (!confirmTargetChapters(targetChapters)) {
      return;
    }
    try {
      const res = await api.startExport(project.id, {
        formats,
        chapter_ids: selectedChapterIds.length > 0 ? selectedChapterIds : undefined,
        loudnorm,
        mp3_bitrate: mp3Bitrate,
        m4b_bitrate: m4bBitrate,
      });
      onTrackJob(res.job, async () => {
        await loadExports();
      });
    } catch (e: unknown) {
      alert((e as Error).message);
    }
  };

  const applyRangeSelect = () => {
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
    setSelectedChapterIds((prev) => Array.from(new Set([...prev, ...ids])));
  };

  const createBundleFromSelected = () => {
    if (selectedChapterIds.length === 0) {
      alert('请先在左侧勾选要合并到同一个文件的章节');
      return;
    }
    const ordered = chapters.filter((c) => selectedChapterIds.includes(c.id));
    const first = ordered[0];
    const last = ordered[ordered.length - 1];
    const defaultName =
      ordered.length === 1
        ? first.title
        : `${first.title.replace(/（\d+）$/, '')}_至_${last.title.replace(/（\d+）$/, '')}`;
    setBundles((prev) => [
      ...prev,
      { id: `${Date.now()}_${Math.random()}`, name: defaultName, chapter_ids: ordered.map((c) => c.id) },
    ]);
    setExportMode('bundles');
  };

  const autoGroupByBaseTitle = () => {
    const map = new Map<string, string[]>();
    for (const ch of chapters) {
      const base = ch.title.replace(/（\d+）$/, '').trim() || ch.title;
      if (!map.has(base)) map.set(base, []);
      map.get(base)!.push(ch.id);
    }
    setBundles(
      Array.from(map.entries()).map(([name, ids], i) => ({
        id: `base_${i}_${Date.now()}`,
        name,
        chapter_ids: ids,
      }))
    );
    setExportMode('bundles');
  };

  const autoGroupByVolume = () => {
    const map = new Map<string, string[]>();
    for (const ch of chapters) {
      const vol = (ch.volume_title || '正文').trim();
      if (!map.has(vol)) map.set(vol, []);
      map.get(vol)!.push(ch.id);
    }
    setBundles(
      Array.from(map.entries()).map(([name, ids], i) => ({
        id: `vol_${i}_${Date.now()}`,
        name,
        chapter_ids: ids,
      }))
    );
    setExportMode('bundles');
  };

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
      {/* 批量合成区 */}
      <div className="space-y-4 lg:col-span-6">
        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
          <h2 className="mb-1 flex items-center gap-2 text-base font-semibold text-stone-900">
            <Headphones className="h-5 w-5 text-amber-600" />
            批量配音合成
          </h2>
          <p className="mb-4 text-xs text-stone-500">
            当前进度：{doneLines} / {totalLines} 句已完成 · 声学质检告警：{warningLines} 句
          </p>

          <div className="mb-3 space-y-2 rounded-xl bg-stone-50 p-3 text-xs">
            <label className="flex items-center gap-2 text-stone-700">
              <input
                type="checkbox"
                checked={onlyPending}
                onChange={(e) => setOnlyPending(e.target.checked)}
                className="rounded border-stone-300 text-amber-600"
              />
              断点续跑（仅合成未完成或有质检告警的句子）
            </label>
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="flex flex-wrap gap-1">
                <button
                  type="button"
                  onClick={() => setSelectedChapterIds(chapters.map((c) => c.id))}
                  className="rounded border border-stone-200 bg-white px-2 py-0.5 text-[11px] text-stone-600 hover:bg-stone-100"
                >
                  全选
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedChapterIds([])}
                  className="rounded border border-stone-200 bg-white px-2 py-0.5 text-[11px] text-stone-600 hover:bg-stone-100"
                >
                  清空
                </button>
                <button
                  type="button"
                  onClick={() =>
                    setSelectedChapterIds(chapters.filter((c) => c.done_line_count > 0).map((c) => c.id))
                  }
                  className="rounded border border-stone-200 bg-white px-2 py-0.5 text-[11px] text-stone-600 hover:bg-stone-100"
                >
                  仅选已合成
                </button>
                <button
                  type="button"
                  disabled={
                    selectedChapterIds.length === 0 ||
                    !chapters.some((c) => selectedChapterIds.includes(c.id) && c.done_line_count > 0)
                  }
                  onClick={() => handleClearAudio(selectedChapterIds, `所选 ${selectedChapterIds.length} 章`)}
                  className="inline-flex items-center gap-1 rounded border border-red-200 bg-white px-2 py-0.5 text-[11px] text-red-600 hover:bg-red-50 disabled:opacity-40"
                >
                  <Trash2 className="h-3 w-3" />
                  清空已选语音
                </button>
              </div>
              <div className="flex items-center gap-1">
                <input
                  type="text"
                  value={rangeInput}
                  onChange={(e) => setRangeInput(e.target.value)}
                  placeholder="1-5"
                  className="w-16 rounded border border-stone-200 bg-white px-1.5 py-0.5 text-[11px]"
                />
                <button
                  type="button"
                  onClick={applyRangeSelect}
                  className="rounded bg-stone-800 px-2 py-0.5 text-[11px] text-white hover:bg-stone-700"
                >
                  范围勾选
                </button>
              </div>
            </div>
          </div>

          <div className="mb-4 max-h-64 select-none space-y-1.5 overflow-y-auto pr-1">
            {chapters.map((ch, idx) => {
              const checked = selectedChapterIds.includes(ch.id);
              return (
                <div
                  key={ch.id}
                  onClick={(e) => {
                    const { nextIds, nextAnchor } = computeNextSelection(
                      chapters,
                      selectedChapterIds,
                      idx,
                      lastAnchorIdx,
                      e
                    );
                    setSelectedChapterIds(nextIds);
                    setLastAnchorIdx(nextAnchor);
                  }}
                  title="点击勾选；支持 Shift 连续多选 / Ctrl 多选"
                  className={`flex cursor-pointer items-center justify-between rounded-lg border px-3 py-2 text-xs transition ${
                    checked ? 'border-amber-400 bg-amber-50/40' : 'border-stone-200 hover:bg-stone-50'
                  }`}
                >
                  <div className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={checked}
                      readOnly
                      className="rounded border-stone-300 text-amber-600"
                    />
                    <span className="font-medium text-stone-800">
                      {ch.chapter_index}. {ch.title}
                    </span>
                  </div>
                  <span className="flex items-center gap-2 text-stone-500">
                    {ch.script_status === 'done' && ch.line_count > 0 ? (
                      <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700">
                        已编排
                      </span>
                    ) : (
                      <span className="rounded bg-stone-100 px-1.5 py-0.5 text-[10px] text-stone-400">
                        未编排
                      </span>
                    )}
                    <span>
                      {ch.done_line_count}/{ch.line_count} 句
                    </span>
                    {ch.done_line_count > 0 && (
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleClearAudio([ch.id], ch.title);
                        }}
                        title="删除本章所有已合成语音"
                        className="rounded border border-red-200 bg-white px-1.5 py-0.5 text-[10px] text-red-600 hover:bg-red-50"
                      >
                        <Trash2 className="inline h-3 w-3" /> 清空语音
                      </button>
                    )}
                  </span>
                </div>
              );
            })}
          </div>

          <button
            onClick={handleSynthesize}
            disabled={totalLines === 0}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-amber-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-amber-700 disabled:opacity-40"
          >
            <Play className="h-4 w-4" />
            开始批量配音合成
          </button>
        </div>
      </div>

      {/* 导出区 */}
      <div className="space-y-4 lg:col-span-6">
        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
          <h2 className="mb-3 flex flex-wrap items-center justify-between gap-2 text-base font-semibold text-stone-900">
            <span className="flex items-center gap-2">
              <FileAudio className="h-5 w-5 text-amber-600" />
              导出有声书
            </span>
            <div className="inline-flex rounded-lg border border-stone-200 bg-stone-100 p-0.5 text-xs font-normal">
              <button
                type="button"
                onClick={() => setExportMode('default')}
                className={`rounded-md px-2.5 py-1 transition ${
                  exportMode === 'default' ? 'bg-white font-medium text-stone-900 shadow-2xs' : 'text-stone-600'
                }`}
              >
                按章 / 整书导出
              </button>
              <button
                type="button"
                onClick={() => setExportMode('bundles')}
                className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 transition ${
                  exportMode === 'bundles' ? 'bg-white font-medium text-amber-700 shadow-2xs' : 'text-stone-600'
                }`}
              >
                <Layers className="h-3.5 w-3.5" />
                合并章节分组 ({bundles.length})
              </button>
            </div>
          </h2>

          {exportMode === 'bundles' && (
            <div className="mb-4 space-y-3 rounded-xl border border-amber-200 bg-amber-50/50 p-3.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-stone-800">自由划分：每组导出为一个独立音频文件</span>
                <div className="flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    onClick={createBundleFromSelected}
                    className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-amber-700"
                  >
                    <FolderPlus className="h-3 w-3" />
                    把左侧已选 ({selectedChapterIds.length}章) 建为一组
                  </button>
                  <button
                    type="button"
                    onClick={autoGroupByBaseTitle}
                    className="rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-[11px] text-stone-700 hover:bg-stone-100"
                  >
                    合并同章(1)(2)
                  </button>
                  <button
                    type="button"
                    onClick={autoGroupByVolume}
                    className="rounded-lg border border-stone-300 bg-white px-2.5 py-1 text-[11px] text-stone-700 hover:bg-stone-100"
                  >
                    按卷一键分组
                  </button>
                </div>
              </div>

              {bundles.length === 0 ? (
                <div className="rounded-lg border border-dashed border-amber-300 bg-white/70 py-4 text-center text-stone-500">
                  在左侧勾选若干章节后点「把左侧已选建为一组」，或直接点上方「按卷一键分组 / 合并同章(1)(2)」
                </div>
              ) : (
                <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
                  {bundles.map((b, bIdx) => (
                    <div key={b.id} className="rounded-lg border border-stone-200 bg-white p-2.5">
                      <div className="mb-2 flex items-center gap-2">
                        <span className="font-mono text-[11px] text-stone-400">#{bIdx + 1}</span>
                        <input
                          type="text"
                          value={b.name}
                          onChange={(e) =>
                            setBundles((prev) =>
                              prev.map((x) => (x.id === b.id ? { ...x, name: e.target.value } : x))
                            )
                          }
                          placeholder="导出文件名"
                          className="flex-1 rounded border border-stone-200 px-2 py-1 text-xs font-medium text-stone-900"
                        />
                        {selectedChapterIds.length > 0 && (
                          <button
                            type="button"
                            onClick={() =>
                              setBundles((prev) =>
                                prev.map((x) =>
                                  x.id === b.id
                                    ? { ...x, chapter_ids: Array.from(new Set([...x.chapter_ids, ...selectedChapterIds])) }
                                    : x
                                )
                              )
                            }
                            className="inline-flex items-center gap-0.5 rounded bg-stone-100 px-2 py-1 text-[11px] text-stone-700 hover:bg-stone-200"
                            title="把左侧勾选的章节追加到这一组"
                          >
                            <Plus className="h-3 w-3" /> 追加已选
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => setBundles((prev) => prev.filter((x) => x.id !== b.id))}
                          className="rounded p-1 text-stone-400 hover:bg-rose-50 hover:text-rose-600"
                          title="删除此分组"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                      <div className="flex flex-wrap gap-1">
                        {b.chapter_ids.map((cid) => {
                          const ch = chapters.find((c) => c.id === cid);
                          return (
                            <span
                              key={cid}
                              className="inline-flex items-center gap-1 rounded bg-stone-100 px-1.5 py-0.5 text-[11px] text-stone-700"
                            >
                              {ch ? `${ch.chapter_index}.${ch.title}` : cid}
                              <button
                                type="button"
                                onClick={() =>
                                  setBundles((prev) =>
                                    prev.map((x) =>
                                      x.id === b.id
                                        ? { ...x, chapter_ids: x.chapter_ids.filter((id) => id !== cid) }
                                        : x
                                    )
                                  )
                                }
                                className="text-stone-400 hover:text-rose-600"
                              >
                                <X className="h-3 w-3" />
                              </button>
                            </span>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          <div className="mb-4 grid grid-cols-2 gap-2.5 text-xs">
            {[
              { id: 'm4b', title: '整书 .m4b', desc: '带章节目录与封面，适合听书 App' },
              { id: 'mp3', title: '分章 .mp3', desc: '每章独立文件，通用播放器可用' },
              { id: 'lrc', title: '同步歌词 .lrc', desc: '播放时同步显示台词文字' },
              { id: 'srt', title: '字幕文件 .srt', desc: '用于视频剪辑或播放器字幕' },
            ].map((item) => {
              const checked = formats.includes(item.id as 'mp3' | 'm4b' | 'lrc' | 'srt');
              return (
                <label
                  key={item.id}
                  className={`flex cursor-pointer items-start gap-2.5 rounded-xl border p-3 transition ${
                    checked
                      ? 'border-amber-500 bg-amber-50/70 text-stone-900'
                      : 'border-stone-200 text-stone-600 hover:bg-stone-50'
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleFormat(item.id as 'mp3' | 'm4b' | 'lrc' | 'srt')}
                    className="mt-0.5 rounded border-stone-300 text-amber-600"
                  />
                  <span className="min-w-0">
                    <span className="block font-medium text-stone-900">{item.title}</span>
                    <span className="mt-0.5 block text-[11px] text-stone-500">{item.desc}</span>
                  </span>
                </label>
              );
            })}
          </div>

          <details className="mb-4 rounded-xl border border-stone-200 bg-stone-50/60 px-3.5 py-2.5 text-xs">
            <summary className="cursor-pointer select-none font-medium text-stone-700">
              音频参数设置（MP3 {mp3Bitrate} · M4B {m4bBitrate} · {loudnorm ? '已开启音量均衡' : '未均衡音量'}）
            </summary>
            <div className="mt-3 space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <label className="block">
                  <span className="mb-1 block text-stone-600">MP3 码率</span>
                  <select
                    value={mp3Bitrate}
                    onChange={(e) => setMp3Bitrate(e.target.value)}
                    className="w-full rounded-lg border border-stone-300 bg-white px-2.5 py-1.5"
                  >
                    <option value="128k">128 kbps</option>
                    <option value="192k">192 kbps（推荐）</option>
                    <option value="320k">320 kbps</option>
                  </select>
                </label>
                <label className="block">
                  <span className="mb-1 block text-stone-600">M4B (AAC) 码率</span>
                  <select
                    value={m4bBitrate}
                    onChange={(e) => setM4bBitrate(e.target.value)}
                    className="w-full rounded-lg border border-stone-300 bg-white px-2.5 py-1.5"
                  >
                    <option value="96k">96 kbps</option>
                    <option value="128k">128 kbps（推荐）</option>
                    <option value="192k">192 kbps</option>
                  </select>
                </label>
              </div>
              <label className="flex items-center gap-2 text-stone-700">
                <input
                  type="checkbox"
                  checked={loudnorm}
                  onChange={(e) => setLoudnorm(e.target.checked)}
                  className="rounded border-stone-300 text-amber-600"
                />
                自动统一各角色音量（EBU R128 响度归一化，推荐开启）
              </label>
            </div>
          </details>

          <div
            className={`mb-3 rounded-lg px-3 py-2 text-xs ${
              doneLines === 0
                ? 'bg-stone-100 text-stone-600'
                : exportMode === 'bundles' && bundles.length === 0
                ? 'bg-amber-50 text-amber-800'
                : 'bg-emerald-50 text-emerald-800'
            }`}
          >
            {doneLines === 0
              ? '当前还没有已合成的语音：请先在左侧勾选章节，点击「开始批量配音合成」。'
              : exportMode === 'bundles' && bundles.length === 0
              ? '当前处于「合并章节分组」模式，请先在上方建立至少 1 个分组。'
              : exportMode === 'bundles'
              ? `准备就绪：将按上方 ${bundles.length} 个自定义分组导出成品。`
              : selectedChapterIds.length > 0
              ? `准备就绪：将导出左侧已勾选的 ${selectedChapterIds.length} 章（全书共 ${doneLines} 句已合成）。`
              : `准备就绪：左侧未单独勾选章节，将默认导出全书已合成的章节（共 ${doneLines} 句）。`}
          </div>

          <button
            onClick={handleExport}
            disabled={doneLines === 0 || (exportMode === 'bundles' && bundles.length === 0)}
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-stone-900 px-5 py-2.5 text-sm font-medium text-white hover:bg-stone-800 disabled:opacity-40"
          >
            <Download className="h-4 w-4" />
            {doneLines === 0 ? '请先完成左侧语音合成' : '生成并导出有声书'}
          </button>
        </div>

        {/* 导出文件列表 */}
        <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-stone-800">已生成成品（{exportsList.length}）</h3>
              {exportDir && (
                <div className="mt-0.5 truncate text-[11px] text-stone-400" title={exportDir}>
                  本地目录：{exportDir}
                </div>
              )}
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => api.openExportFolder(project.id).catch((e) => alert(e.message))}
                className="inline-flex items-center gap-1 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-800 hover:bg-amber-100"
              >
                <FolderOpen className="h-3.5 w-3.5" />
                打开导出文件夹
              </button>
              <button onClick={loadExports} className="inline-flex items-center gap-1 text-xs text-amber-700 hover:underline">
                <RefreshCw className="h-3 w-3" /> 刷新
              </button>
            </div>
          </div>
          {exportsList.length === 0 ? (
            <div className="py-6 text-center text-xs text-stone-400">暂无导出文件</div>
          ) : (
            <div className="max-h-60 space-y-2 overflow-y-auto pr-1">
              {exportsList.map((f) => (
                <div
                  key={f.filename}
                  className="flex items-center justify-between rounded-xl border border-stone-200 bg-stone-50/70 px-3.5 py-2 text-xs"
                >
                  <div className="min-w-0 flex-1 pr-3">
                    <div className="truncate font-medium text-stone-800">{f.filename}</div>
                    <div className="text-[11px] text-stone-400">
                      {(f.size_bytes / 1024 / 1024).toFixed(2)} MB · {f.ext.toUpperCase()} · 已保存在本地
                    </div>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => api.openExportFolder(project.id, f.filename).catch((e) => alert(e.message))}
                      className="inline-flex items-center gap-1 rounded-lg bg-white px-2.5 py-1.5 font-medium text-stone-700 shadow-2xs ring-1 ring-stone-200 hover:bg-stone-100"
                      title="在资源管理器中定位该文件"
                    >
                      <FolderOpen className="h-3.5 w-3.5 text-amber-600" />
                      定位
                    </button>
                    <a
                      href={f.download_url}
                      download={f.filename}
                      className="inline-flex items-center gap-1 rounded-lg bg-white px-2.5 py-1.5 font-medium text-amber-700 shadow-2xs ring-1 ring-stone-200 hover:bg-amber-50"
                      title="另存副本到其他目录"
                    >
                      <Download className="h-3.5 w-3.5" />
                      另存
                    </a>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
