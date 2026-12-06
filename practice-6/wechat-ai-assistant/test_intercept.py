# -*- coding: utf-8 -*-
"""
拦截链路自测
==============
不依赖人工按键，逐项验证各组件的正确性。

运行：python test_intercept.py
"""
import ctypes
import sys
import time

sys.path.insert(0, ".")

results = []


def check(name, cond, detail=""):
    results.append((name, bool(cond), detail))
    print("%s %s %s" % ("[PASS]" if cond else "[FAIL]", name, detail))


def test_clipboard():
    """剪贴板读写"""
    import input_reader as ir
    ir.set_clipboard("测试内容ABC")
    time.sleep(0.03)
    got = ir.get_clipboard()
    check("剪贴板写入/读取", got == "测试内容ABC", repr(got))

    ir.clear_clipboard()
    got2 = ir.get_clipboard()
    check("剪贴板清空", got2 is None or got2 == "", repr(got2))


def test_interceptor_init():
    """拦截器初始化与钩子"""
    import interceptor as I
    it = I.SendInterceptor(lambda t: True)
    ok = it.start()
    check("键盘钩子安装", ok, "handle=%s" % it.hook)
    it.stop()
    check("键盘钩子卸载", it.hook is None)


def test_wechat_window():
    """微信窗口定位（微信未运行时跳过）"""
    import interceptor as I
    hwnd = I.find_wechat_hwnd()
    if hwnd:
        check("找到微信窗口", True, "hwnd=%s" % hex(hwnd))
    else:
        # 微信没开 -> 不算失败，记录为跳过
        print("[SKIP] 找到微信窗口（微信未运行，跳过）")
        results.append(("找到微信窗口", True, "skipped"))


def test_ime_composing():
    """输入法状态检测（不应抛异常）"""
    import interceptor as I
    try:
        v = I._ime_is_composing()
        check("输入法状态检测", isinstance(v, bool), "composing=%s" % v)
    except Exception as e:
        check("输入法状态检测", False, str(e))


def test_judge():
    """判别引擎"""
    import judge
    cases = [
        ("你就是个傻逼", "block"),
        ("你为什么还没做完", "revise"),
        ("改的咋样了？", "ok"),
    ]
    for text, expect in cases:
        r = judge.judge(text)
        check("判别「%s」" % text[:8], r["verdict"] == expect,
              "got=%s expect=%s" % (r["verdict"], expect))


def test_judge_timeout():
    """判别性能（必须足够快，否则用户会等）"""
    import judge
    t0 = time.time()
    for _ in range(3):
        judge.judge("这是一句普通的测试消息")
    elapsed = (time.time() - t0) / 3
    check("判别耗时 < 0.1s", elapsed < 0.1, "avg=%.3fs" % elapsed)


def test_interceptor_logic():
    """拦截器回调逻辑（模拟：不真实按键）"""
    import interceptor as I

    captured = {"text": None, "allow": None}

    def on_text(t):
        captured["text"] = t
        return False   # 拦截

    it = I.SendInterceptor(on_text)

    # 直接调用 _handle_enter（跳过钩子和真实按键）
    import input_reader as ir
    orig = ir.read_input_box
    ir.read_input_box = lambda timeout_ms=150: "模拟输入的内容"
    try:
        it._handle_enter()
        check("拦截器读到内容", captured["text"] == "模拟输入的内容",
              repr(captured["text"]))
        check("拦截后 busy 复位", it._busy is False, "busy=%s" % it._busy)
    finally:
        ir.read_input_box = orig


def test_empty_input():
    """空输入应放行"""
    import interceptor as I
    import input_reader as ir
    released = {"v": False}

    it = I.SendInterceptor(lambda t: False)
    it._release = lambda: released.update(v=True)

    orig = ir.read_input_box
    ir.read_input_box = lambda timeout_ms=150: ""
    try:
        it._handle_enter()
        check("空输入放行", released["v"] is True, "released=%s" % released["v"])
    finally:
        ir.read_input_box = orig



def test_prompt_window():
    """提示窗组件（需要 Qt）"""
    try:
        import types, os
        HERE = os.path.dirname(os.path.abspath(__file__))
        src = open(os.path.join(HERE, "main_intercept.py"), encoding="utf-8").read()
        src = src.replace('if __name__ == "__main__":\n    main()', "")
        mod = types.ModuleType("mi")
        mod.__dict__["__file__"] = os.path.join(HERE, "main_intercept.py")
        exec(compile(src, "main_intercept.py", "exec"), mod.__dict__)

        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import Qt
        import sys as _sys
        app = QApplication.instance() or QApplication(_sys.argv)

        w = mod.PromptWindow()
        ok_all = True
        for verdict, expect in (("block", "建议不要发送"),
                                ("revise", "建议修改"),
                                ("ok", "可以发送")):
            r = {"verdict": verdict, "reason": "测试", "problems": [], "rewrite": ""}
            w.show_result("测试内容", r, None)
            if w.title.text() != expect:
                ok_all = False
        flags_ok = bool(w.windowFlags() & Qt.WindowStaysOnTopHint)
        nofocus_ok = w.testAttribute(Qt.WA_ShowWithoutActivating)
        w.close()
        check("提示窗三档显示", ok_all)
        check("提示窗置顶", flags_ok)
        check("提示窗不抢焦点", nofocus_ok)
    except Exception as e:
        check("提示窗组件", False, str(e))


def main():
    print("=" * 50)
    print("拦截模式链路自测")
    print("=" * 50)

    for fn in (test_clipboard, test_interceptor_init, test_wechat_window,
               test_ime_composing, test_judge, test_judge_timeout,
               test_interceptor_logic, test_empty_input, test_prompt_window):
        try:
            fn()
        except Exception as e:
            import traceback
            traceback.print_exc()
            check(fn.__name__, False, str(e))
        print()

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print("=" * 50)
    print("结果：%d/%d 通过" % (passed, total))
    if passed < total:
        print("\n失败项：")
        for name, ok, detail in results:
            if not ok:
                print("  -", name, detail)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
