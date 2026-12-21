# OCI Free ARM Hunter

Oracle Cloud Always Free `VM.Standard.A1.Flex` (**2 OCPU / 12 GB RAM**) üçün GitHub Actions üzərində 24/7 işləyən yüngül skript.

## Xüsusiyyətlər
- Əlavə paket tələb etmir (yalnız `python3` və `openssl`).
- Hər 15 dəqiqədən bir işə düşür, 24 dəqiqə ərzində bütün AD-lərdə (`AD-1`, `AD-2`, `AD-3`) hər 60 saniyədən bir cəhd edir.
- Rate limit (`429`) olduqda avtomatik gözləmə müddətini artırır (backoff).
- VM yaranan kimi (və ya artıq mövcuddursa) **workflow-u avtomatik dayandırır (disable)**.
- İstəyə bağlı Gmail SMTP ilə email bildirişi göndərir.

## GitHub Secrets (Settings → Secrets and variables → Actions)
Məcburi:
- `OCI_USER_OCID`
- `OCI_FINGERPRINT`
- `OCI_TENANCY_OCID`
- `OCI_REGION` (məsələn: `eu-frankfurt-1`)
- `OCI_PRIVATE_KEY` (`.pem` faylının tam məzmunu)
- `SSH_PUBLIC_KEY` (`ssh-ed25519 ...` açarının məzmunu)

İstəyə bağlı (email bildirişi üçün):
- `SMTP_USER` (Gmail ünvanı)
- `SMTP_PASS` (Google App Password)
- `SMTP_TO` (bildirişin gələcəyi email)

> **Təhlükəsizlik:** Private key və OCID dəyərlərini heç vaxt koda yazmayın, yalnız **GitHub Secrets**-də saxlayın.
