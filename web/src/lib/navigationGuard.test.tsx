import { fireEvent, render, screen } from "@testing-library/react";
import {
  createMemoryRouter,
  Link,
  RouterProvider,
  type RouteObject,
} from "react-router-dom";
import { describe, expect, it } from "vitest";
import { NavigationGuard, useUnsavedChangesGuard } from "./navigationGuard";

function DirtyPage() {
  useUnsavedChangesGuard(true);
  return (
    <>
      <h1>编辑页</h1>
      <Link to="/next">离开</Link>
    </>
  );
}

function NextPage() {
  return <h1>下一页</h1>;
}

const routes: RouteObject[] = [
  {
    element: (
      <>
        <DirtyPage />
        <NavigationGuard />
      </>
    ),
    path: "/dirty",
  },
  {
    element: (
      <>
        <NextPage />
        <NavigationGuard />
      </>
    ),
    path: "/next",
  },
];

describe("global navigation guard", () => {
  it("blocks SPA navigation when dirty and keeps beforeunload protection", async () => {
    const router = createMemoryRouter(routes, { initialEntries: ["/dirty"] });
    render(<RouterProvider router={router} />);

    const beforeUnload = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(beforeUnload);
    expect(beforeUnload.defaultPrevented).toBe(true);

    fireEvent.click(screen.getByRole("link", { name: "离开" }));
    expect(await screen.findByRole("dialog", { name: "放弃未保存修改？" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/dirty");

    fireEvent.click(screen.getByRole("button", { name: "取消并关闭" }));
    expect(screen.queryByRole("dialog", { name: "放弃未保存修改？" })).not.toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/dirty");

    fireEvent.click(screen.getByRole("link", { name: "离开" }));
    fireEvent.click(await screen.findByRole("button", { name: "放弃并离开" }));
    expect(router.state.location.pathname).toBe("/next");
  });
});
