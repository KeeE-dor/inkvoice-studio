import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, Search, X } from 'lucide-react';

export interface VoiceOption {
  value: string;
  label: string;
  group: string;
  searchText?: string;
}

interface Props {
  value: string;
  placeholder: string;
  options: VoiceOption[];
  onChange: (nextValue: string) => void;
}

/** 计算单条选项与多关键词的模糊匹配得分，不匹配返回 -1。 */
function fuzzyScore(haystack: string, tokens: string[]): number {
  let total = 0;
  for (const tok of tokens) {
    const idx = haystack.indexOf(tok);
    if (idx !== -1) {
      // 连续子串命中：越靠前分数越高
      total += 100 - Math.min(idx, 60);
      continue;
    }
    // 退化为按字符顺序的模糊子序列匹配（如 "玛纳" 匹配 "玛恩纳"）
    let pos = -1;
    let gap = 0;
    let matched = true;
    for (let i = 0; i < tok.length; i++) {
      const next = haystack.indexOf(tok[i], pos + 1);
      if (next === -1) {
        matched = false;
        break;
      }
      if (pos !== -1) gap += next - pos - 1;
      pos = next;
    }
    if (!matched) return -1;
    total += Math.max(1, 30 - gap);
  }
  return total;
}

const MAX_RENDERED = 80;

export const VoiceSearchSelect: React.FC<Props> = ({ value, placeholder, options, onChange }) => {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIdx, setActiveIdx] = useState(0);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const selectedOption = useMemo(() => options.find((o) => o.value === value) || null, [options, value]);

  const filtered = useMemo(() => {
    const tokens = query
      .trim()
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean);
    if (tokens.length === 0) return options;

    const scored: { opt: VoiceOption; score: number }[] = [];
    for (const opt of options) {
      const hay = (opt.searchText || `${opt.label} ${opt.value} ${opt.group}`).toLowerCase();
      const sc = fuzzyScore(hay, tokens);
      if (sc >= 0) scored.push({ opt, score: sc });
    }
    scored.sort((a, b) => b.score - a.score);
    return scored.map((s) => s.opt);
  }, [options, query]);

  const visible = useMemo(() => filtered.slice(0, MAX_RENDERED), [filtered]);

  useEffect(() => {
    setActiveIdx(0);
  }, [query, open]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => inputRef.current?.focus(), 0);
    const onDocMouseDown = (e: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', onDocMouseDown);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('mousedown', onDocMouseDown);
    };
  }, [open]);

  const handleSelect = (opt: VoiceOption) => {
    setOpen(false);
    setQuery('');
    if (opt.value !== value) {
      onChange(opt.value);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActiveIdx((i) => Math.min(visible.length - 1, i + 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIdx((i) => Math.max(0, i - 1));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      if (visible[activeIdx]) {
        handleSelect(visible[activeIdx]);
      }
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setOpen(false);
    }
  };

  return (
    <div ref={containerRef} className="relative min-w-0">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        title={selectedOption ? selectedOption.label : placeholder}
        className={`flex w-full items-center justify-between gap-1.5 rounded-lg border px-2.5 py-1.5 text-left text-xs transition ${
          open
            ? 'border-amber-500 bg-white ring-1 ring-amber-500/30'
            : 'border-stone-200 bg-white hover:border-stone-300'
        }`}
      >
        <span className={`truncate ${selectedOption ? 'text-stone-800' : 'text-stone-400'}`}>
          {selectedOption ? selectedOption.label : placeholder}
        </span>
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-stone-400 transition-transform ${open ? 'rotate-180' : ''}`}
        />
      </button>

      {open && (
        <div className="absolute right-0 left-0 z-40 mt-1 min-w-[260px] overflow-hidden rounded-xl border border-stone-200 bg-white shadow-xl">
          <div className="flex items-center gap-1.5 border-b border-stone-100 bg-stone-50/80 px-2.5 py-2">
            <Search className="h-3.5 w-3.5 shrink-0 text-stone-400" />
            <input
              ref={inputRef}
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="模糊搜索音色：如 玛恩纳 / 男 低沉 / 老年女..."
              className="w-full bg-transparent text-xs text-stone-800 placeholder:text-stone-400 focus:outline-none"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                className="rounded p-0.5 text-stone-400 hover:bg-stone-200/70 hover:text-stone-600"
                title="清空搜索"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>

          <div className="flex items-center justify-between border-b border-stone-100 px-2.5 py-1 text-[10px] text-stone-400">
            <span>
              {query.trim() ? `匹配 ${filtered.length} / ${options.length} 个音色` : `共 ${options.length} 个可用音色`}
            </span>
            <span>空格分多词 · ↑↓选择 · Enter确认</span>
          </div>

          <div className="max-h-64 overflow-y-auto py-1">
            {visible.length === 0 ? (
              <div className="px-3 py-6 text-center text-xs text-stone-400">未找到匹配的音色</div>
            ) : (
              visible.map((opt, idx) => {
                const isSelected = opt.value === value;
                const isActive = idx === activeIdx;
                const showGroup = idx === 0 || visible[idx - 1].group !== opt.group;
                return (
                  <React.Fragment key={`${opt.group}-${opt.value}`}>
                    {showGroup && (
                      <div className="px-2.5 pt-1.5 pb-0.5 text-[10px] font-semibold tracking-wide text-stone-400">
                        {opt.group}
                      </div>
                    )}
                    <button
                      type="button"
                      onMouseEnter={() => setActiveIdx(idx)}
                      onClick={() => handleSelect(opt)}
                      className={`flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs transition ${
                        isActive
                          ? 'bg-amber-50 text-amber-900'
                          : isSelected
                          ? 'bg-stone-50 font-medium text-stone-900'
                          : 'text-stone-700 hover:bg-stone-50'
                      }`}
                    >
                      <span className="truncate">{opt.label}</span>
                      {isSelected && <Check className="h-3.5 w-3.5 shrink-0 text-amber-600" />}
                    </button>
                  </React.Fragment>
                );
              })
            )}
            {filtered.length > MAX_RENDERED && (
              <div className="border-t border-stone-100 px-2.5 py-1.5 text-center text-[10px] text-stone-400">
                仅显示前 {MAX_RENDERED} 项（共 {filtered.length} 项），继续输入关键词缩小范围
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
