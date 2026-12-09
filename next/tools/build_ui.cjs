// Compile the actual imported TailAdmin utilities plus existing SAURES classes.
const fs=require('node:fs');const path=require('node:path');const {compile}=require('tailwindcss');
const root=path.join(__dirname,'../apps/web/src');
async function main(){
 const theme=fs.readFileSync(require.resolve('tailwindcss/theme.css'),'utf8');
 const css=theme+'\n'+fs.readFileSync(path.join(root,'tailwind.input.css'),'utf8');
 const compiler=await compile(css);
 const candidates=['flex','items-center','gap-2','gap-3','font-semibold','bg-brand','text-surface','rounded-lg','min-w-0','w-full','justify-between','min-w-full',
 'group/card','flex-col','gap-5','rounded-xl','border','border-gray-200','bg-white','p-5','data-[size=sm]:p-4','sm:p-6','dark:border-gray-800','dark:bg-white/3','group-data-[size=sm]/card:gap-1','text-theme-xl','mb-2','font-medium','text-gray-800','group-data-[size=sm]/card:mb-1','dark:text-white/90','[div[data-slot=card-header]_&]:mb-0','text-sm','leading-normal','text-gray-500','dark:text-gray-400','col-start-2','row-span-2','row-start-1','self-start','justify-self-end','border-t','border-gray-100','pt-4','animate-pulse','rounded-md','bg-gray-500'];
 fs.writeFileSync(path.join(root,'tailwind.generated.css'),compiler.build(candidates));
}
main().catch(e=>{console.error(e);process.exitCode=1;});
