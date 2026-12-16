// 由 UKUI KWin 在运行时加载：Win(Super/Meta)+M 呼出/隐藏备忘录窗口。
// 动作名带版本，KWin 不会为已存在的同名动作重新绑定快捷键。
registerShortcut("DshMemoToggle", "Memo: Show / Hide", "Meta+M", function() {
    callDBus("org.dsh.Memo", "/Memo", "local.Memo.MemoService", "Toggle");
});
