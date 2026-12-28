import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type CompositionEvent,
} from "react";

/**
 * 兼容中文输入法的受控输入状态。
 *
 * 输入法组合期间（拼音尚未上屏）只更新本地显示值，不提交给外部；
 * 组合结束后再把最终文本一次性提交，避免拼音串混入搜索词或触发路由重渲染。
 */
export function useComposedInput(
  externalValue: string,
  onCommit: (value: string) => void,
) {
  const [value, setValue] = useState(externalValue);
  const composingRef = useRef(false);
  const commitRef = useRef(onCommit);

  useEffect(() => {
    commitRef.current = onCommit;
  });

  useEffect(() => {
    if (!composingRef.current) setValue(externalValue);
  }, [externalValue]);

  return {
    value,
    onChange(event: ChangeEvent<HTMLInputElement>) {
      const next = event.target.value;
      setValue(next);
      const composing =
        composingRef.current ||
        ("isComposing" in event.nativeEvent && Boolean(event.nativeEvent.isComposing));
      if (!composing) commitRef.current(next);
    },
    onCompositionStart() {
      composingRef.current = true;
    },
    onCompositionEnd(event: CompositionEvent<HTMLInputElement>) {
      composingRef.current = false;
      const next = event.currentTarget.value;
      setValue(next);
      commitRef.current(next);
    },
  };
}

/** 统一搜索文本：全角/半角归一化并忽略大小写。 */
export function normalizeSearchText(text: string): string {
  return text.normalize("NFKC").toLowerCase();
}

/** 按空白拆词，所有词都命中才算匹配。 */
export function matchesSearchTerms(haystack: string, query: string): boolean {
  return scoreSearchTerms(haystack, query) !== null;
}

/**
 * 搜索评分：每个词优先匹配连续子串，其次匹配非连续字符（模糊匹配）。
 * 返回 null 表示有词未命中；得分越高越靠前。
 */
export function scoreSearchTerms(haystack: string, query: string): number | null {
  const terms = normalizeSearchText(query).split(/\s+/).filter(Boolean);
  if (terms.length === 0) return 0;
  const normalized = normalizeSearchText(haystack);
  let total = 0;
  for (const term of terms) {
    const index = normalized.indexOf(term);
    if (index >= 0) {
      total += 1000 - Math.min(index, 200) + term.length * 10;
      continue;
    }
    let termIndex = 0;
    let start = -1;
    let last = -1;
    let gaps = 0;
    for (let i = 0; i < normalized.length && termIndex < term.length; i++) {
      if (normalized[i] !== term[termIndex]) continue;
      if (start < 0) start = i;
      if (last >= 0) gaps += i - last - 1;
      last = i;
      termIndex++;
    }
    if (termIndex < term.length) return null;
    total += 300 - Math.min(start, 100) - Math.min(gaps, 100);
  }
  return total;
}
