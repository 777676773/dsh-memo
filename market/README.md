# 上架到 dsh-market

仓库：<https://github.com/777676773/dsh-memo>

DSH 插件市场（dsh-market）展示的是 [awesome-dsh-plugin](https://github.com/awesome-dsh-plugin/awesome-dsh-plugin) 仓库里的条目。
**上架 = 向该仓库提一个 PR，只新增 `data/plugins/777676773__dsh-memo.yml`**；不需要向 dshmarket 仓库提条目。

## 条目内容

见 [entry.yml](entry.yml)，直接复制为 awesome 仓库的 `data/plugins/777676773__dsh-memo.yml`。

## 投稿流程

1. 仓库创建满 **1 天**，并设置 topic `dsh-plugin`。
2. Fork `awesome-dsh-plugin/awesome-dsh-plugin`。
3. 在 fork 里新增 `data/plugins/777676773__dsh-memo.yml`，内容复制 `market/entry.yml`。
4. 向 `awesome-dsh-plugin/awesome-dsh-plugin` 的 `main` 分支提交 PR，一个 PR 只提交这一个 yml。
5. 合并后站点和 dsh-market 会自动收录，通常一天内生效。

## 安装验证

```bash
dsh plugin --profile web add github:777676773/dsh-memo
# 或使用 Release 附件
dsh plugin --profile web add https://github.com/777676773/dsh-memo/releases/download/v1.0.1/dsh-memo-1.0.1.tgz
```
