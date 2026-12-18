# 预算受限的编程记录回放

从同一匿名账号前12题中选取最多4个首试结果，预测第13题首个提交能否通过。只读取先前记录，不能据此判断真人面试打断次数、AI使用或独立完成工程项目的能力。这个目录只做离线研究，不向Studio发布模型参数。

## 数据与环境

使用[Project CodeNet的元数据说明](https://github.com/IBM/Project_CodeNet)和[iNeil77镜像的固定版本](https://huggingface.co/datasets/iNeil77/CodeNet/tree/1e28cfa9f8eb2df763ad2514af11afd6e92dd07a)。遵循原数据和镜像的使用要求。在仓库外的本地证据目录中，将该版本的Python、Java和C分片分别放进raw/Python、raw/Java、raw/C，保留原文件名。将[文件与LFS摘要清单](https://huggingface.co/api/datasets/iNeil77/CodeNet/revision/1e28cfa9f8eb2df763ad2514af11afd6e92dd07a?blobs=true)保存成source.json。prepare.py核对版本与每个分片的SHA256。只选择匿名账号、题号、提交顺序、秒级时间及裁决，不读取或执行提交代码。原始分片含程序文本，不加入仓库。

验证环境为Windows、CPython 3.13.9、DuckDB 2.0.1、NumPy 2.5.5、SciPy 1.18.1、scikit-learn 1.9.1。使用独立环境，限制BLAS为单线程。研究脚本使用断言做完整性检查，不要开启Python优化模式。

## 复现

在证据目录运行。以下PowerShell示例将脚本根目录作为变量传入。每个阶段使用全新的输出目录，保留既有证据。正式实验应把评测目标交给另一位管理者，仅在预测清单封存后交给评分进程。这里的文件摘要用于本地复核，无法阻止具有写权限的人重新生成摘要。

```powershell
$bench = '你的B工作树绝对路径/benchmarks/transfer'
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
foreach ($language in 'Python','Java','C') {
    python "$bench/prepare.py" $language
    if ($LASTEXITCODE) { throw '准备失败' }
    $folder = 'prepared-' + $language.ToLowerInvariant()
    $runner = switch ($language) {
        Python { "$bench/run.py" }
        Java { "$bench/marginal/replicate.py" }
        C { "$bench/cold/coverage.py" }
    }
    python $runner develop $folder
    if ($LASTEXITCODE) { throw '开发组运行失败' }
    python $runner seal $folder
    if ($LASTEXITCODE) { throw '封存失败' }
    if ($language -eq 'C') { python $runner score $folder }
    else { python "$bench/evaluate.py" $folder }
    if ($LASTEXITCODE) { throw '核分失败' }
}
python "$bench/analysis/matched.py"
```

- prepare.py以首条记录为准，时间并列与异常裁决分开处理。第13题在2020年1月前完成为训练，1月至5月为开发，6月开始为测试。第12题与第13题跨分界的记录排除。先保留Python，再从Java排除Python账号，从C排除前两种语言的所有账号。
- develop使用训练组约三分之一的独立账号估计题目通过率，其余训练账号拟合逻辑回归。开发组选择固定策略。每次预测只能访问已有题号、先后顺序、时间和自己选择的结果。最难优先使用估计通过率最低的题，缺少参考时回退到参考组均值。
- seal验证开发阶段写出的lock.json，生成逐账号预测、查询序号、结果、摘要和消耗。score阶段才读取目标表。outputs以outcomes.json、paired.csv和predictions目录为准。额外12次方案只作超预算参照。条件似然或局部回归的额外计算由本地CPU承担，时间不能解释为候选人作答时长。
- Python轮比较基于后验不确定度的早停。Java轮计算后两次观测的四种二元组合对最终预测的影响，按价值在2次和4次间选择，任一按时间排序的账号前缀都满足平均最多3次。C轮在12个历史题完全没有参考通过率时保留0.5，其他账号沿用开发组最强固定4次。
- analysis/matched.py在三批标签已经揭晓后提出，仅用开发组拟合二次校准，检查完全缺少参考时保留组均值的代价。它不写入封存预测。原始三轮是不同假设，不能合并排名，也不能用事后选择的方案证明泛化。
