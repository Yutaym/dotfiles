-- markdown ファイル全体で、treesitter により見出しごとに折りたたむ（2026/12/08 にユーザーが決めた。Ctrl+G の claude-prompt-*.md で試して広げた）。
-- 左端の列（foldcolumn）のクリックか za で開閉する。最初はすべて開いておく（foldlevel=99）。
-- 「> 」付きの引用の中の見出しも、treesitter なら畳める（標準の markdown_folding では畳めない）。
vim.api.nvim_create_autocmd("BufWinEnter", {
    group = vim.api.nvim_create_augroup("MarkdownFold", { clear = true }),
    callback = function()
        if vim.bo.filetype ~= "markdown" then
            return
        end
        vim.opt_local.foldmethod = "expr"
        vim.opt_local.foldexpr = "v:lua.vim.treesitter.foldexpr()"
        vim.opt_local.foldenable = true
        vim.opt_local.foldlevel = 99
        vim.opt_local.foldcolumn = "1"
    end,
})
