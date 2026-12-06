# encoding: utf-8
# pdf2sketchup.rb — Extension loader for RBZ package (SketchUp Extension Manager).
# This file must be at the RBZ root. It registers the extension and points to pdf2sketchup/main.

require 'sketchup.rb'
require 'extensions.rb'

module PDF2SketchUp
  unless file_loaded?(__FILE__)
    # Glowna wtyczka (import scene.json) — ladowana jako extension
    ext = SketchupExtension.new('PDF2SketchUp — CAD PDF Importer', 'pdf2sketchup/main')
    ext.description = 'Deterministyczny import scene.json z pipeline pdf2sketchup: ściany (inw-ściany), nadproża/parapety (dziedziczą tag), podłoga/sufit (inw-podłoga/inw-sufit). Źródło: vector PDF z AutoCAD DWG to PDF.pc3 z warstwami. Wrapper Importuj Wektorowy PDF wywołuje pdf2sketchup.exe cicho.'
    ext.version     = '0.1.1'
    ext.creator     = 'AutoSKP'
    ext.copyright   = '2026 AutoSKP, MIT'
    Sketchup.register_extension(ext, true)
    # Wrapper Importuj Wektorowy PDF laduje sie zawsze (nie jako extension, ale jako skrypt po rejestracji)
    # Zeby byl dostepny od razu bez wlaczania extension w Managerze, ladujemy go bezposrednio
    begin
      # Zaladuj wrapper jesli istnieje (RBZ full) — jesli brak exe, wrapper i tak pokaze messagebox
      require_relative 'pdf2sketchup/import_vector_pdf'
    rescue LoadError => e
      # Cichy fallback — wrapper nie jest krytyczny
      puts "PDF2SketchUp wrapper not loaded: #{e.message}"
    end
    file_loaded(__FILE__)
  end
end
