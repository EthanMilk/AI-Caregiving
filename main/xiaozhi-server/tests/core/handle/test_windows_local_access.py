"""The privileged helper is tested against bytes, never against system hosts."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

POWERSHELL = shutil.which('pwsh') or shutil.which('powershell')
pytestmark = pytest.mark.skipif(sys.platform != 'win32' or not POWERSHELL, reason='Windows local access helper')
SCRIPT = Path(__file__).resolve().parents[5] / 'scripts/Set-XiaozhiLocalAccess.ps1'


def run(body):
    result = subprocess.run([POWERSHELL, '-NoProfile', '-NonInteractive', '-Command', '-'],
        input="$ErrorActionPreference='Stop'\n. '" + str(SCRIPT).replace("'", "''") + "'\n" + body,
        text=True, encoding='utf-8', capture_output=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'VERIFIED' in result.stdout, result.stdout + result.stderr


@pytest.mark.parametrize('encoding', ['utf8', 'unicode', 'bigendianunicode'])
def test_mapping_preserves_all_existing_bytes_and_is_idempotent(encoding):
    run(f"""
$e=[Text.Encoding]::GetEncoding('{encoding}')
[byte[]]$before=$e.GetPreamble()+$e.GetBytes("# private entries`r`n10.2.3.4 other.local alias # keep`r`n")
$after=New-XiaozhiHostsBytes $before 'xz-test.local'
for($i=0;$i -lt $before.Length;$i++){{if($after[$i] -ne $before[$i]){{throw 'Existing bytes changed'}}}}
$text=$e.GetString($after).TrimStart([char]0xfeff)
if(@(Get-XiaozhiHostMapping $text 'xz-test.local')[0] -ne '127.0.0.1'){{throw 'Missing loopback mapping'}}
if(@(Get-XiaozhiHostMapping $text 'other.local')[0] -ne '10.2.3.4'){{throw 'Other hostname changed'}}
$twice=New-XiaozhiHostsBytes $after 'xz-test.local'
if((Get-XiaozhiBytesHash $after) -ne (Get-XiaozhiBytesHash $twice)){{throw 'Duplicate mapping added'}}
Write-Output VERIFIED
""")


def test_conflicting_alias_is_rejected_and_comments_do_not_count_as_mappings():
    run("""
$bytes=[Text.Encoding]::UTF8.GetBytes("10.1.2.3 XZ-TEST.LOCAL other.local`n")
$blocked=$false
try{$null=New-XiaozhiHostsBytes $bytes 'xz-test.local'}catch{$blocked=$true}
if(-not $blocked){throw 'Existing conflicting mapping overwritten'}
$comment=[Text.Encoding]::UTF8.GetBytes("# 198.19.0.2 xz-test.local`n")
$after=New-XiaozhiHostsBytes $comment 'xz-test.local'
if(@(Get-XiaozhiHostMapping ([Text.Encoding]::UTF8.GetString($after)) 'xz-test.local')[0] -ne '127.0.0.1'){throw 'Comment treated as mapping'}
Write-Output VERIFIED
""")


@pytest.mark.parametrize('name', ['x.local extra.local', 'x.local\n10.0.0.1 injected.local', 'http://x.local', 'x.example.com'])
def test_only_one_valid_local_hostname_can_be_written(name):
    run("""
$blocked=$false
try{$null=New-XiaozhiHostsBytes ([byte[]]@()) (ConvertFrom-Json '%s')}catch{$blocked=$true}
if(-not $blocked){throw 'Invalid hostname accepted'}
Write-Output VERIFIED
""" % json.dumps(name).replace("'", "''"))
