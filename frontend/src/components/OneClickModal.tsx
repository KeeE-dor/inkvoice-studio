import React, { useEffect, useRef, useState } from 'react';
import { Loader2, Rocket, X } from 'lucide-react';
import type { Chapter } from '../types';
import { computeNextSelection } from '../utils/selection';

interface Props {
  open: boolean;
  projectTitle: string;
  chapters: Chapter[];
  onClose: () => void;
  onStart: (opts: {
    chapter_ids?: string[];
    formats: string[];
    enable_review?: boolean;
  }) => Promise<void>;
}

const FORMAT_OPTIONS: { id: 'm4b' | 'mp3' | 'lrc' | 'srt'; label: string }[] = [
  { id: 'm4b', label: '整书 .m4b' },
  { id: 'mp3', label: '分章 .mp3' },
  { id: 'lrc', label: '.lrc 歌词' },
  { id: 'srt', label: '.srt 字幕' },
];

export const OneClickModal: React.FC<Props> = ({
  open,
  projectTitle,
  chapters,
  onClose,
  onStart,
}) => {
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [formats, setFormats] = useState<string[]>(['mp3', 'lrc', 'm4b']);
  const [enableReview, setEnableReview] = useState(false);
  const [rangeInput, setRangeInput] = useState('1-5');
  const [lastAnchorIdx, setLastAnchorIdx] = useState<number | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (open && !wasOpenRef.current) {
      setSelectedIds(chapters.map((c) => c.id));
      setFormats(['mp3', 'lrc', 'm4b']);
      setEnableReview(false);
      setRangeInput('1-5');
      setLastAnchorIdx(null);
      setSubmitting(false);
    }
    wasOpenRef.current = open;
  }, [open, chapters]);

  if (!open) return null;

  const applyRangeSelect = () => {
    const m = rangeInput.trim().match(/^(\d+)\s*[-~到至]\s*(\d+)$/);
    if (!m) {
      alert('请输入类似 1-5 的章节序号范围');
      return;
    }
    const start = Math.min(Number(m[1]), Number(m[2]));
    const end = Math.max(Number(m[1]), Number(m[2]));
    const ids = chapters
      .filter((c) => c.chapter_index >= start && c.chapter_index <= end)
      .map((c) => c.id);
    if (ids.length === 0) {
      alert(`未找到序号 ${start}-${end} 对应的章节`);
      return;
    }
    setSelectedIds((prev) =>
      prev.length === chapters.length ? ids : Array.from(new Set([...prev, ...ids]))
    );
  };

  const toggleFormat = (fmt: string) => {
    setFormats((prev) =>
      prev.includes(fmt) ? prev.filter((x) => x !== fmt) : [...prev, fmt]
    );
  };

  const handleConfirm = async () => {
    if (selectedIds.length === 0 || formats.length === 0) return;
    setSubmitting(true);
    try {
      await onStart({
        chapter_ids: selectedIds.length === chapters.length ? undefined : selectedIds,
        formats,
        enable_review: enableReview,
      });
    } finally {
      setSubmitting(false);
    }
  };

  const isWholeBook = chapters.length > 0 && selectedIds.length === chapters.length;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-stone-900/50 p-4 backdrop-blur-xs">
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl">
        <div className="flex items-start justify-between border-b border-stone-200 px-6 py-4">
          <div>
            <h2 className="text-lg font-semibold text-stone-900">
              一键生成有声书（《{projectTitle}》）
            </h2>
            <p className="mt-0.5 text-xs text-stone-500">
              选择要生成的章节范围，自动完成：剧情分析 → 智能配音色 → 剧本编排 → 语音合成 → 成品导出（已完成步骤自动跳过）
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-stone-400 hover:bg-stone-100 hover:text-stone-700"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto p-6">
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-stone-200 bg-stone-50 p-3">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={() => setSelectedIds(chapters.map((c) => c.id))}
                className="rounded-lg border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100"
              >
                全选
              </button>
              <button
                type="button"
                onClick={() => setSelectedIds([])}
                className="rounded-lg border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-stone-700 hover:bg-stone-100"
              >
                清空
              </button>
              <button
                type="button"
                onClick={() =>
                  setSelectedIds(
                    chapters
                      .filter((c) => c.line_count === 0 || c.done_line_count < c.line_count)
                      .map((c) => c.id)
                  )
                }
                className="rounded-lg border border-stone-200 bg-white px-2.5 py-1 text-xs font-medium text-amber-700 hover:bg-amber-50"
              >
                仅选未完成
              </button>
              <div className="flex items-center gap-1 pl-1">
                <input
                  type="text"
                  value={rangeInput}
                  onChange={(e) => setRangeInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault();
                      applyRangeSelect();
                    }
                  }}
                  placeholder="1-5"
                  className="w-16 rounded-lg border border-stone-300 bg-white px-2 py-1 text-xs focus:border-amber-500 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={applyRangeSelect}
                  className="rounded-lg bg-stone-800 px-2.5 py-1 text-xs font-medium text-white hover:bg-stone-900"
                >
                  范围勾选
                </button>
              </div>
            </div>
            <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-medium text-amber-800">
              已选 {selectedIds.length} / {chapters.length} 章
            </span>
          </div>

          <div className="max-h-64 select-none space-y-1.5 overflow-y-auto pr-1">
            {chapters.map((ch, idx) => {
              const checked = selectedIds.includes(ch.id);
              return (
                <div
                  key={ch.id}
                  onClick={(e) => {
                    const { nextIds, nextAnchor } = computeNextSelection(
                      chapters,
                      selectedIds,
                      idx,
                      lastAnchorIdx,
                      e
                    );
                    setSelectedIds(nextIds);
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
                  </span>
                </div>
              );
            })}
          </div>

          <div>
            <div className="mb-2 text-xs font-medium text-stone-700">自动导出格式</div>
            <div className="flex flex-wrap gap-2">
              {FORMAT_OPTIONS.map((opt) => {
                const active = formats.includes(opt.id);
                return (
                  <label
                    key={opt.id}
                    className={`flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs transition ${
                      active
                        ? 'border-amber-400 bg-amber-50/60 font-medium text-amber-900'
                        : 'border-stone-200 bg-white text-stone-600 hover:bg-stone-50'
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={active}
                      onChange={() => toggleFormat(opt.id)}
                      className="rounded border-stone-300 text-amber-600"
                    />
                    {opt.label}
                  </label>
                );
              })}
            </div>
          </div>

          <label className="flex cursor-pointer items-center gap-2 rounded-xl border border-stone-200 bg-stone-50 px-3 py-2 text-xs text-stone-700">
            <input
              type="checkbox"
              checked={enableReview}
              onChange={(e) => setEnableReview(e.target.checked)}
              className="rounded border-stone-300 text-amber-600"
            />
            启用 LLM 二轮审校（关闭时每编排完 5000 字片段立即直推语音合成，速度更快）
          </label>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-stone-200 bg-stone-50 px-6 py-3.5">
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-xl border border-stone-300 bg-white px-4 py-2 text-xs font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-50"
          >
            取消
          </button>
          <button
            type="button"
            onClick={handleConfirm}
            disabled={submitting || selectedIds.length === 0 || formats.length === 0}
            className="inline-flex items-center gap-1.5 rounded-xl bg-gradient-to-r from-amber-600 to-orange-600 px-4 py-2 text-xs font-semibold text-white shadow-xs transition hover:from-amber-700 hover:to-orange-700 disabled:opacity-50"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Rocket className="h-3.5 w-3.5" />
            )}
            开始一键生成（{isWholeBook ? '全书' : `${selectedIds.length} 章`}）
          </button>
        </div>
      </div>
    </div>
  );
};
