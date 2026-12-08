-- Claude Code の外部エディタ（Ctrl+G）で開く claude-prompt-*.md の、前の返答の「# 」を「> 」に置き換える。
-- 「# 」のままだと全行が markdown の見出しになり、コードブロックや表の表示が崩れる。
-- Claude Code は保存後に「Write your reply below this line」の行までを丸ごと消すので、置き換えても送られない。
vim.api.nvim_create_autocmd("BufReadPost", {
    group = vim.api.nvim_create_augroup("ClaudePromptQuote", { clear = true }),
    pattern = "claude-prompt-*.md",
    callback = function(args)
        local lines = vim.api.nvim_buf_get_lines(args.buf, 0, -1, false)
        if not (lines[1] or ""):find("Claude's last response", 1, true) then
            return
        end
        local mark
        for i, line in ipairs(lines) do
            if line:find("^# .*Write your reply below this line") then
                mark = i
                break
            end
        end
        if not mark then
            return
        end
        -- 見出し行（1 行目）と区切りの行は残し、あいだの返答だけを引用にする
        local body = {}
        for i = 2, mark - 1 do
            body[#body + 1] = (lines[i]:gsub("^#", ">", 1))
        end
        -- u で置き換え前に戻らないように、取り消し履歴に残さない
        local undolevels = vim.bo[args.buf].undolevels
        vim.bo[args.buf].undolevels = -1
        vim.api.nvim_buf_set_lines(args.buf, 1, mark - 1, false, body)
        vim.bo[args.buf].undolevels = undolevels
        vim.bo[args.buf].modified = false
    end,
})
-- Claude Code の外部エディタで開いたときだけ、行を折り返さない
vim.api.nvim_create_autocmd("BufWinEnter", {
    group = vim.api.nvim_create_augroup("ClaudePromptNoWrap", { clear = true }),
    pattern = "claude-prompt-*.md",
    callback = function()
        vim.opt_local.wrap = false
        -- 試し（2026/12/07）: treesitter で見出しごとに折りたたむ。左端の列（foldcolumn）をクリックか za で開閉。最初はすべて開いておく
        vim.opt_local.foldmethod = "expr"
        vim.opt_local.foldexpr = "v:lua.vim.treesitter.foldexpr()"
        vim.opt_local.foldenable = true
        vim.opt_local.foldlevel = 99
        vim.opt_local.foldcolumn = "1"
    end,
})
