import { ref, watch } from 'vue';

// Measure the actual plotting area after the sidebar, scales and padding.
export function useChartWidth(plot) {
  const width = ref(0);
  watch(plot, (node, _, onCleanup) => {
    if (!node) return;
    const observer = new ResizeObserver(([entry]) => { width.value = entry.contentRect.width; });
    observer.observe(node);
    onCleanup(() => observer.disconnect());
  });
  return width;
}
