import type React from 'react';

/**
 * 计算支持 Shift 连续区间勾选、Ctrl/Meta 追加切换的条目 ID 集合。
 */
export function computeNextSelection(
  items: { id: string }[],
  currentSelected: string[],
  clickedIndex: number,
  anchorIndex: number | null,
  event: Pick<React.MouseEvent, 'shiftKey' | 'ctrlKey' | 'metaKey'>,
): { nextIds: string[]; nextAnchor: number } {
  const clicked = items[clickedIndex];
  if (!clicked) {
    return { nextIds: currentSelected, nextAnchor: clickedIndex };
  }

  if (event.shiftKey && anchorIndex !== null && anchorIndex >= 0 && anchorIndex < items.length) {
    const start = Math.min(anchorIndex, clickedIndex);
    const end = Math.max(anchorIndex, clickedIndex);
    const rangeIds = items.slice(start, end + 1).map((c) => c.id);
    return {
      nextIds: Array.from(new Set([...currentSelected, ...rangeIds])),
      nextAnchor: anchorIndex,
    };
  }

  const exists = currentSelected.includes(clicked.id);
  const nextIds = exists
    ? currentSelected.filter((id) => id !== clicked.id)
    : [...currentSelected, clicked.id];
  return { nextIds, nextAnchor: clickedIndex };
}
