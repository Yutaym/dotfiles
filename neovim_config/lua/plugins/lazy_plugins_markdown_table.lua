return {
    {
        -- 幅の広い markdown の表を、セル内で折り返して表示する（本文は変えない）
        -- 既定はオフ。markdown のバッファで :MarkdownTableToggle（<leader>Mt）を使って切り替える
        "ice345/markdown-table-wrap.nvim",
        version = "^1",
        cond = function() return vim.g.vscode == nil end,
        ft = { "markdown" },
        opts = {
            auto_preview = false,
            preview_mode = "inline",
            inline_mode = "replace",
            inline_wrap_scope = "always",
        },
        config = function(_, opts)
            require("markdown-table-wrap").setup(opts)
            local function toggle()
                local on = not vim.b.markdown_table_wrap
                vim.b.markdown_table_wrap = on
                -- render-markdown.nvim の表の描画と重ならないように、オンの間はこのバッファで止める
                local render = require("render-markdown")
                if on then
                    render.buf_disable()
                    vim.cmd("MarkdownTableEnableAutoPreview")
                else
                    vim.cmd("MarkdownTableDisableAutoPreview")
                    render.buf_enable()
                end
                vim.notify("表の折り返し: " .. (on and "オン" or "オフ"))
            end
            local function attach(buf)
                vim.api.nvim_buf_create_user_command(buf, "MarkdownTableToggle", toggle, {})
                for _, lhs in ipairs({ "<leader>Mt", "<leader>MT" }) do
                    vim.keymap.set("n", lhs, toggle, { buffer = buf, desc = "Markdown: 表の折り返しを切り替え" })
                end
            end
            vim.api.nvim_create_autocmd("FileType", {
                group = vim.api.nvim_create_augroup("MarkdownTableToggle", { clear = true }),
                pattern = "markdown",
                callback = function(args) attach(args.buf) end,
            })
            -- 読み込みのきっかけになったバッファにも付ける
            if vim.bo.filetype == "markdown" then
                attach(vim.api.nvim_get_current_buf())
            end
        end,
    },
}
