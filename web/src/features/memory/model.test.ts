import { describe, expect, it } from "vitest";
import { createNebulaFixture } from "./fixtures";
import { clusterLabel, isMemoryPoint, pointKey } from "./model";

describe("memory model", () => {
  it("maps clusterIndex to the global clusters array and timeline points to their session cluster", () => {
    const clusters = createNebulaFixture().clusters;
    expect(clusterLabel(clusters, 2, 5)).toBe("会话 #42");
    expect(clusterLabel(clusters, 4, 5)).toBe("会话 #42");
    expect(clusterLabel(clusters, 4, 6)).toBe("会话 #43");
    expect(clusterLabel(clusters, 3, 8)).toBe("用户 #92994d68");
    expect(clusterLabel(clusters, 4, 5)).not.toContain("时间轨道聚类");

    const perTierPayload = [
      { tier: 2, label: "会话 #99", size: 1, shown: 1, x: 0, y: 0, z: 0 },
    ];
    expect(clusterLabel(perTierPayload, 2, 0)).toBe("会话 #99");
  });

  it("accepts timeline points but rejects malformed point metadata", () => {
    expect(isMemoryPoint([0, 0, 0, 4, 0, 0])).toBe(true);
    expect(isMemoryPoint([0, 0, 0, 9, 0, "fact-1"])).toBe(false);
    expect(isMemoryPoint([0, 0, 0, 0, -1, "fact-1"])).toBe(false);
    expect(isMemoryPoint([0, 0, 0, 0, 0, { id: "fact-1" }])).toBe(false);
  });

  it("builds unique stable keys for repeated timeline ids using coordinates", () => {
    const point = [0.1, 0.2, 0.3, 0, 0, "opaque-id"] as const;
    const samePoint = [0.1, 0.2, 0.3, 0, 0, "opaque-id"] as const;
    const otherTier = [0.1, 0.2, 0.3, 2, 0, "opaque-id"] as const;
    const otherCluster = [0.1, 0.2, 0.3, 0, 1, "opaque-id"] as const;
    const otherCoord = [0.4, 0.2, 0.3, 0, 0, "opaque-id"] as const;

    expect(pointKey(point)).toBe(pointKey(samePoint));
    expect(pointKey(point)).not.toBe(pointKey(otherTier));
    expect(pointKey(point)).not.toBe(pointKey(otherCluster));
    expect(pointKey(point)).not.toBe(pointKey(otherCoord));

    const timeline = createNebulaFixture().points.filter((item) => item[3] === 4);
    expect(timeline.length).toBeGreaterThan(1);
    expect(new Set(timeline.map(pointKey)).size).toBe(timeline.length);
    const allPoints = createNebulaFixture().points;
    expect(new Set(allPoints.map(pointKey)).size).toBe(allPoints.length);
  });
});
