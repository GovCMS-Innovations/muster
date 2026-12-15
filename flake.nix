{
  description = "muster: tickets across projects, a kanban with review steps, for people and agents";

  # The same release as nixos-config, so the package shares its Python.
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      py = pkgs.python3;
    in
    {
      packages.${system}.default = py.pkgs.buildPythonApplication {
        pname = "muster";
        version = "0.1.0";
        pyproject = true;
        src = ./.;
        build-system = [ py.pkgs.setuptools ];
        dependencies = [ py.pkgs.pyyaml ];
        nativeCheckInputs = [ py.pkgs.pytestCheckHook pkgs.git ];
      };

      devShells.${system}.default = pkgs.mkShell {
        packages = [ (py.withPackages (p: [ p.pyyaml p.pytest ])) pkgs.git ];
      };
    };
}
