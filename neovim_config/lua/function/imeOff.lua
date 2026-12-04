-- Windows の IME をオフにする。次の 2 つのときに働く。
--   - 挿入モードを抜けたとき
--   - Claude Code の外部エディタ（Ctrl+G）で claude-prompt-*.md を開いたとき
-- 方式は autohotkey_config/esc-ime-off.ahk と同じで、前面ウィンドウの IME 制御用ウィンドウに「オフ」を送る。
local M = {}
if vim.fn.has("win32") == 0 then
    return M
end

local ffi = require("ffi")
ffi.cdef([[
    void* GetForegroundWindow(void);
    void* ImmGetDefaultIMEWnd(void* hwnd);
    intptr_t SendMessageTimeoutW(void* hwnd, unsigned int msg, uintptr_t wparam, intptr_t lparam,
                                 unsigned int flags, unsigned int timeout, uintptr_t* result);
]])
local user32 = ffi.load("user32")
local imm32 = ffi.load("imm32")

-- WM_IME_CONTROL を送る。command は IMC_GETOPENSTATUS(0x5) か IMC_SETOPENSTATUS(0x6)
function M.control(command, value)
    local ime = imm32.ImmGetDefaultIMEWnd(user32.GetForegroundWindow())
    if ime == nil then
        return nil
    end
    local result = ffi.new("uintptr_t[1]")
    -- SMTO_ABORTIFHUNG(0x2)。相手が固まっていても nvim を止めないように、100ms で打ち切る
    if user32.SendMessageTimeoutW(ime, 0x283, command, value, 0x2, 100, result) == 0 then
        return nil
    end
    return tonumber(result[0])
end

function M.off()
    -- 画面のない nvim（--headless など）では、無関係な前面ウィンドウの IME を切らない
    if #vim.api.nvim_list_uis() > 0 then
        M.control(0x6, 0)
    end
end

local group = vim.api.nvim_create_augroup("ImeOff", { clear = true })
vim.api.nvim_create_autocmd("InsertLeave", { group = group, callback = M.off })
-- ファイルを読む時点では画面がまだつながっていないので、UIEnter で判定する
vim.api.nvim_create_autocmd("UIEnter", {
    group = group,
    callback = function()
        if vim.fs.basename(vim.api.nvim_buf_get_name(0)):match("^claude%-prompt%-.*%.md$") then
            M.off()
        end
    end,
})

return M
