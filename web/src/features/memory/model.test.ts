import { describe, expect, it } from "vitest";
import { createNebulaFixture } from "./fixtures";
import { clusterLabel, isMemoryPoint, pointKey } from "./model";

describe("memory model", () => {
  it("resolves both per-tier and global cluster indexes", () => {
    const clusters = createNebulaFixture().clusters;
    expect(clusterLabel(clusters, 2, 0)).toBe("会话摘要");

    const globalClusters = clusters.map((cluster, index) => ({
      ...cluster,
      clusterIndex: index,
    }));
    expect(clusterLabel(globalClusters, 2, 3)).toBe("会话摘要");
  });

  it("accepts timeline points but rejects malformed point metadata", () => {
    expect(isMemoryPoint([0, 0, 0, 4, 0, 0])).toBe(true);
    expect(isMemoryPoint([0, 0, 0, 9, 0, "fact-1"])).toBe(false);
    expect(isMemoryPoint([0, 0, 0, 0, -1, "fact-1"])).toBe(false);
    expect(isMemoryPoint([0, 0, 0, 0, 0, { id: "fact-1" }])).toBe(false);
  });

  it("builds stable keys that distinguish repeated ids across tiers and clusters", () => {
    const point = [0.1, 0.2, 0.3, 0, 0, "opaque-id"] as const;
    const samePoint = [0.1, 0.2, 0.3, 0, 0, "opaque-id"] as const;
    const otherTier = [0.1, 0.2, 0.3, 2, 0, "opaque-id"] as const;
    const otherCluster = [0.1, 0.2, 0.3, 0, 1, "opaque-id"] as const;

    expect(pointKey(point)).toBe(pointKey(samePoint));
    expect(pointKey(point)).not.toBe(pointKey(otherTier));
    expect(pointKey(point)).not.toBe(pointKey(otherCluster));
  });
});
