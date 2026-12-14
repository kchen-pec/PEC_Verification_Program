from setuptools import find_namespace_packages, setup

setup(
    name="cli-anything-pec",
    version="1.0.0",
    description="Command-line harness for PEC Panel Part Verification",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    package_data={"cli_anything.pec": ["skills/*.md"]},
    python_requires=">=3.11",
    install_requires=["click"],
    entry_points={
        "console_scripts": ["cli-anything-pec=cli_anything.pec.pec_cli:main"]
    },
)
