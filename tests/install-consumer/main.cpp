#include <CString.h>
#include <string_view>
int main()
{
    const CString text("installed gs2lib");
    return text.length() == 16 && std::string_view(text.text(), text.length()) == "installed gs2lib" ? 0 : 1;
}
